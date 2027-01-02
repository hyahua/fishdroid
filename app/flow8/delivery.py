"""API 5 rich deliveries. Resolve recipients only in the host."""
import asyncio
import base64
import re
import stat
import time
import hashlib
import json
import os
from pathlib import Path


def forbidden(text):
    flat=re.sub(r"\s+","",text)
    return flat.startswith(("赠送金币","赠送道具","商店购买")) or flat in ("是","确认","确定") or "[CQ:" in flat.upper()


MIB = 1024 ** 2
PRIVATE = {"admins", "account_admins", "global_admins"}
GROUP = {"group_a", "group_b", "group"}
COMMON = {"on_timer", "on_panel", "on_command", "on_schedule", "on_rare"}
IDENT = re.compile(r"[1-9][0-9]{4,11}")
TAG = re.compile(r"[A-Za-z0-9_-]{1,96}")


class Rejected(ValueError):
    pass


def check(condition, code="invalid"):
    if not condition:
        raise Rejected(code)


def targets(p, uid, role):
    result = set()
    if role in ("admins", "account_admins"):
        result.update(p._admin_qq_for(uid))
    if role in ("admins", "global_admins"):
        result.update(p._global_admin_ids())
    return sorted({str(x) for x in result if IDENT.fullmatch(str(x))})


def route(p, uid, to, item):
    if to in PRIVATE:
        return targets(p, uid, to)
    if to == "group":
        return [str(item.get("group", ""))]
    return [str(p._acc_get_for(uid, to, "") or "")]


def local_path(host, name, folder, filename, limit):
    home = host.data / name / "files"
    path = home / folder / filename
    for node in (home.parent, home, path.parent, path):
        check(not node.is_symlink() and not getattr(node, "is_junction", lambda: False)(), "unsafe_path")
    check(path.resolve(strict=True).parent == host.data.resolve()/name/"files"/folder, "unsafe_path")
    info = path.stat()
    check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= limit, "bad_size")
    return path.absolute()


def prepare(host, name, item, kind, private, perms):
    if "nodes" in item:
        check(kind=="forward" and "send_forward" in perms,"permission")
        nodes=item["nodes"]
        check(isinstance(nodes,list) and 1<=len(nodes)<=40 and not {"images","text"}.intersection(item))
        result=[]
        total=0
        for node in nodes:
            check(isinstance(node,dict) and set(node)<={"text","image","images"})
            parts=prepare(host,name,node,"message",private,perms)
            total+=sum(len(x["data"]["file"])-9 for x in parts if x["type"]=="image")
            check(total<=((16*MIB+2)//3)*4+80,"batch_limit")
            result.append(parts)
        return result
    text = item.get("text", "")
    check(isinstance(text, str) and len(text) <= 500 and (private or not forbidden(text)))
    if kind == "file":
        check("send_file" in perms, "permission")
        filename = item["file"]
        check(isinstance(filename, str) and re.fullmatch(r"[\w-]{1,100}\.(?:cbz|zip|pdf|txt|csv|json|png|jpg|jpeg|webp)",filename,re.I), "bad_filename")
        return local_path(host, name, "attachments", filename, 64*MIB)
    if kind == "forward":
        check("send_forward" in perms, "permission")
        images = item.get("images", [])
        check(isinstance(images, list) and 1 <= len(images) <= 40)
    else:
        check(not ("image" in item and "images" in item))
        images = [item["image"]] if "image" in item else item.get("images",[])
        check(isinstance(images,list) and len(images)<=10)
    check(text.strip() or images)
    check(not images or "send_image" in perms, "permission")
    result = [{"type":"text","data":{"text":text}}] if text.strip() else []
    total = 0
    for filename in images:
        check(isinstance(filename,str) and re.fullmatch(r"[\w-]{1,100}\.(?:png|jpe?g|webp)",filename,re.I), "bad_filename")
        path = local_path(host,name,"reports",filename,8*MIB)
        total += path.stat().st_size
        check(total <= 16*MIB, "batch_limit")
        raw = path.read_bytes()
        ext=path.suffix.lower()
        check((ext==".png" and raw.startswith(bytes.fromhex("89504e470d0a1a0a"))) or
              (ext in (".jpg",".jpeg") and raw.startswith(b"\xff\xd8\xff")) or
              (ext==".webp" and raw[:4]==b"RIFF" and raw[8:12]==b"WEBP"),"bad_image")
        result.append({"type":"image","data":{"file":"base64://"+base64.b64encode(raw).decode()}})
    return result



# Host journal. No plugin-supplied paths or destination IDs are used as keys.
COMMON.update(("on_rare_confirmed","on_daily_reset","on_inventory_update","on_item_result",
               "on_cast_success","on_reel_success","on_stamina_change","on_record_update","on_catch"))
LOCAL={"file_list","file_info","file_delete","file_cleanup"}
REMOTE={"group_file_list","group_file_download","group_file_permanent","group_file_delete"}
CONTROL={"delivery_status","file_progress","cancel_delivery"}
FIELDS={"message":{"text","image","images","at","reply"},
        "forward":{"text","images","nodes"},"file":{"file","display_name","folder_id"},
        "recall_message":{"ref"},"get_message":{"message_id"}}
for _op in LOCAL|REMOTE:
    FIELDS[_op]={"file","folder","older_than","folder_id","file_id","ref"}


def valid_id(value):
    return isinstance(value,str) and TAG.fullmatch(value)


def load_rows(path):
    if not path.exists():
        return {}
    check(not path.is_symlink() and path.stat().st_size<=8*MIB,"invalid_journal")
    rows=json.loads(path.read_bytes())
    for row in rows.values():
        if row["status"]=="sending":
            row.update(status="unknown",reason="interrupted")
    return rows


def write_rows(path,raw):
    path.parent.mkdir(exist_ok=True,parents=True)
    tmp=path.with_suffix(".tmp")
    with tmp.open("wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,path)


class Journal:
    def __init__(self,h):
        self.h=h
        self.rows={}
        self.running=set()
        self.lock=asyncio.Lock()
        self.lanes={}
        self.io=asyncio.Semaphore(2)
        h.delivery_progress={}

    def path(self,n):
        return self.h.data/".delivery-queue"/(n+".json")

    async def read(self,n):
        if n in self.rows:
            return self.rows[n]
        async with self.lock:
            if n not in self.rows:
                self.rows[n]=await asyncio.to_thread(load_rows,self.path(n))
        return self.rows[n]

    async def flush(self,n):
        async with self.lock:
            rows=self.rows[n]
            raw=json.dumps(rows,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
            check(len(raw)<=8*MIB,"journal_full")
            task=asyncio.create_task(asyncio.to_thread(write_rows,self.path(n),raw))
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
            active=[r for r in rows.values() if r["status"] in ("queued","sending")]
            last=max(rows.values(),key=lambda r:r["created"],default={})
            state={"queued":"等待","sending":"提交中","submitted":"已提交","failed":"失败",
                   "partial":"部分成功","unknown":"待核对","cancelled":"已取消","timeout":"超时"}
            self.h.delivery_progress[n]="投递待处理 %d · 最近%s %d/%d"%(len(active),
                state.get(last.get("status"),""),list(last.get("results",{}).values()).count("submitted"),len(last.get("targets",[])))


def journal(h):
    if not hasattr(h,"_delivery_log"):
        h._delivery_log=Journal(h)
    return h._delivery_log


def authorize(h,n,gen,uid,msg,item):
    kind,to=item["kind"],item["to"]
    check(isinstance(kind,str) and kind in FIELDS and isinstance(to,str) and to in PRIVATE|GROUP)
    private=to in PRIVATE
    check(h.entries[n]["api_version"]==5 and h.config[n]["mode"] in ("enhance","takeover"),"mode")
    check(h.live(n,gen) and h.active(n,uid) and h.p.enabled and not h.p.dry_run,"inactive")
    check(msg["event"] in COMMON or (not private and msg["event"] in ("on_action","on_trigger","on_query")), "source")
    check("report_target" not in msg,"source")
    perms=set(h.entries[n]["permissions"])
    check("background_task" in perms,"permission")
    if kind in LOCAL:
        check("manage_files" in perms,"permission")
        return ["local"],perms
    check(("send_private" if private else "send_group") in perms,"permission")
    if kind in REMOTE or "folder_id" in item:
        check(not private and "group_files" in perms,"permission")
        if kind=="group_file_download":
            check("manage_files" in perms,"permission")
    if "folder_id" in item:
        check(re.fullmatch(r"/?[\w-]{1,128}",item["folder_id"]),"bad_folder")
    if kind=="recall_message":
        check("recall_own" in perms,"permission")
    if kind=="get_message":
        check(not private and "read_history" in perms,"permission")
    if "at" in item:
        check(not private and "mention_admins" in perms and item["at"] in PRIVATE|{"sender"},"permission")
    if "reply" in item:
        check(not private and "reply" in perms and item["reply"] is True,"permission")
    dests=route(h.p,uid,to,item)
    check(dests and all(IDENT.fullmatch(x) for x in dests),"no_target")
    if not private:
        check(h.permitted(n,uid,dests[0]),"group_denied")
    if item.get("at")=="sender" or "reply" in item:
        check(msg["event"]=="on_command" and str(msg["data"].get("group"))==dests[0] and
              msg.get("command_sender") and h.command_permitted(n,uid,dests[0],msg["data"].get("command"),msg["command_sender"]),"source")
    return dests,perms


def report(h,n,gen,uid,row,**extra):
    results=[row["results"].get(t,"pending") for t in row["targets"]]
    data=dict(source=row["msg"]["event"],to=row["item"]["to"],delivery_id=row["item"]["delivery_id"],
              status=row["status"],reason=row["reason"],submitted=results.count("submitted"),
              total=len(results),outcomes=results,attempt=row.get("attempt",0))
    if row.get("legacy"):
        data["album_token"]=data["delivery_id"]
    data.update(extra)
    if h.live(n,gen) and uid and h.active(n,uid):
        h.emit("on_delivery",uid,n,**data)
        h.note(n,"投递 "+data["status"]+" "+data["reason"])
    return data


def image_stamps(h,n,item):
    result={}
    for node in item.get("nodes",[item]):
        for file in ([node["image"]] if "image" in node else node.get("images",[])):
            check(isinstance(file,str) and re.fullmatch(r"[\w-]{1,100}\.(?:png|jpe?g|webp)",file,re.I),"bad_filename")
            result[file]=stamp(local_path(h,n,"reports",file,8*MIB))
    return result


def stamp(path):
    st=path.stat()
    return [st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns]


async def enqueue(h,n,gen,msg,item):
    uid=msg["uid"] or str(item.get("uid",""))
    tag=item.get("delivery_id")
    row=dict(uid=uid,item=dict(to="",delivery_id=tag if valid_id(tag) else ""),msg=dict(event=msg["event"]),
             status="failed",reason="invalid",targets=[],results={})
    try:
        check(IDENT.fullmatch(uid) and str(item.get("uid",uid))==uid,"wrong_account")
        check(valid_id(tag),"bad_id")
        check(h.live(n,gen) and h.active(n,uid) and h.entries[n]["api_version"]==5,"inactive")
        kind=item["kind"]
        log=journal(h)
        rows=await log.read(n)
        key=uid+":"+tag
        if kind in CONTROL:
            check(valid_id(item["ref"]))
            prior=rows.get(uid+":"+item["ref"])
            check(prior and prior["identity"]==h.config[n].get("sha256",""),"not_found")
            if kind=="cancel_delivery":
                check(prior["status"]=="queued" and (n,key_name(prior)) not in log.running,"already_started")
                prior.update(status="cancelled",reason="cancelled")
                await log.flush(n)
            return report(h,n,gen,uid,prior,request_id=tag)
        check(isinstance(kind,str) and kind in FIELDS)
        check(set(item)<=FIELDS[kind]|{"kind","to","uid","delivery_id","at_time","delay","after","priority","ttl","retries"}|
              ({"group"} if item.get("to")=="group" else set()))
        dests,perms=authorize(h,n,gen,uid,msg,item)
        now=time.time()
        for k,limit in (("priority",1000),("delay",604800),("ttl",86400),("retries",3),("at_time",int(now)+604800)):
            check(type(item.get(k,0)) is int and 0<=item.get(k,0)<=limit,"bad_schedule")
        check(not ("delay" in item and "at_time" in item))
        if "after" in item:
            check(valid_id(item["after"]) and uid+":"+item["after"] in rows and item["after"]!=tag,"dependency")
        identity=h.config[n].get("sha256","")
        if key in rows:
            prior=rows[key]
            check(prior["item"]==item and prior["identity"]==identity,"id_conflict")
            return report(h,n,gen,uid,prior,duplicate=True)
        for k,r in list(rows.items()):
            if r["status"] not in ("queued","sending") and r["created"]<now-14*86400:
                del rows[k]
        check(len(rows)<2048 and sum(r["status"] in ("queued","sending") for r in rows.values())<128,"queue_full")
        check(len(json.dumps(item,ensure_ascii=False).encode())<=32768,"batch_limit")
        due=max(now+item.get("delay",0),item.get("at_time",0))
        info=dict(event=msg["event"],command_sender=msg.get("command_sender"),
                  data={k:v for k,v in msg.get("data",{}).items() if k in ("group","message_id","command")})
        if kind=="file":
            file=await asyncio.to_thread(prepare,h,n,item,kind,item["to"] in PRIVATE,perms)
            row["stamp"]=stamp(file)
        row.update(item=item,msg=info,targets=dests,identity=identity,created=now,due=due,
                   expires=due+item.get("ttl",300),status="queued",reason="waiting",refs={},
                   legacy=bool(msg.get("_legacy_album")))
        if kind in ("message","forward"):
            row["images"]=await asyncio.to_thread(image_stamps,h,n,item)
        check(key not in rows,"id_conflict")
        rows[key]=row
        try:
            await log.flush(n)
        except Exception:
            rows.pop(key,None)
            raise
        return row
    except (ValueError,KeyError,OSError,TypeError,AttributeError) as exc:
        row.update(status="failed",reason=str(exc) if isinstance(exc,Rejected) else "invalid_or_missing")
        return report(h,n,gen,uid,row)


def key_name(row):
    return row["uid"]+":"+row["item"]["delivery_id"]



def local_action(h,n,item,rows):
    folder=item.get("folder","attachments")
    check(folder in ("attachments","reports"))
    root=h.data/n/"files"/folder
    op=item["kind"]
    def safe(file):
        check(isinstance(file,str) and re.fullmatch(r"[\w-]{1,100}\.(?:cbz|zip|pdf|txt|csv|json|png|jpg|jpeg|webp)",file,re.I),"bad_filename")
        return local_path(h,n,folder,file,64*MIB)
    def remove(p):
        for r in rows:
            it=r["item"]
            if r["status"] in ("queued","sending","unknown","partial") and p.name in json.dumps(it,ensure_ascii=False):
                if it["kind"] in ("message","forward","file"):
                    raise Rejected("file_busy")
        p.unlink()
    if op in ("file_info","file_delete"):
        p=safe(item["file"])
        if op=="file_delete":
            remove(p)
            return {"deleted":1}
        digest=hashlib.sha256()
        with p.open("rb") as src:
            for chunk in iter(lambda:src.read(262144),b""):
                digest.update(chunk)
        return dict(name=p.name,size=p.stat().st_size,sha256=digest.hexdigest())
    age=item.get("older_than",86400)
    check(type(age) is int and age>=60)
    files=[]
    if root.exists():
        check(root.resolve()==h.data.resolve()/n/"files"/folder,"unsafe_path")
        for path in root.iterdir():
            try:
                f=safe(path.name)
                st=f.stat()
                if op=="file_cleanup":
                    if st.st_mtime>time.time()-age:
                        continue
                    remove(f)
                files.append(dict(name=f.name,size=st.st_size,modified=int(st.st_mtime)))
                if len(files)>=100:
                    break
            except (OSError,Rejected):
                continue
    return {"files":files} if op=="file_list" else {"deleted":len(files)}


async def download(h,n,item,url,size):
    from urllib.parse import urlsplit
    import aiohttp
    parts=urlsplit(url)
    check(parts.scheme=="https" and parts.hostname and parts.hostname.endswith((".qq.com",".qpic.cn"))
          and parts.port in (None,443) and not parts.username and 0<size<=64*MIB,"unsupported_url")
    file=item["file"]
    check(re.fullmatch(r"[\w-]{1,100}\.(?:cbz|zip|pdf|txt|csv|json|png|jpg|jpeg|webp)",file,re.I),"bad_filename")
    root=h.data/n/"files"/"attachments"
    check(root.resolve()==h.data.resolve()/n/"files"/"attachments","unsafe_path")
    root.mkdir(parents=True,exist_ok=True)
    dest=root/file
    limit=h.entries[n].get("limits",{}).get("disk_mb",512)*MIB
    used=await asyncio.to_thread(lambda:sum(p.stat().st_size for p in root.parent.rglob("*") if p.is_file()))
    check(used+size<=limit,"quota")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90),auto_decompress=False) as sess:
        async with sess.get(url,allow_redirects=False) as response:
            check(response.status==200,"download_failed")
            received=0
            with dest.open("xb") as out:
                try:
                    async for chunk in response.content.iter_chunked(131072):
                        received+=len(chunk)
                        check(received<=size,"bad_size")
                        await asyncio.to_thread(out.write,chunk)
                        h.delivery_progress[n]=f"下载 {received*100//size}%"
                    check(received==size,"bad_size")
                except BaseException:
                    out.close()
                    dest.unlink(missing_ok=True)
                    raise
    return {"file":file,"bytes":size}


async def submit(h,n,row,dest,payload,rows,extra):
    item,uid,msg=row["item"],row["uid"],row["msg"]
    kind=item["kind"]
    if kind in LOCAL:
        extra.update(await asyncio.to_thread(local_action,h,n,item,list(rows.values())))
        return "submitted"
    if kind=="get_message":
        entry=next((x for x in h.history.get((n,uid),()) if x["group"]==dest and x["message_id"]==item["message_id"]),None)
        check(entry,"not_found")
        extra["message"]=entry
        return "submitted"
    hub=h.p.hubs.get(uid)
    if not hub or (getattr(hub,"uin",None) and str(hub.uin)!=uid) or (
            getattr(hub,"_connections",{}) and uid not in hub._connections):
        return "offline"
    private=item["to"] in PRIVATE
    params={"user_id" if private else "group_id":int(dest)}
    async def call(action,params):
        return await asyncio.wait_for(hub.send_action(action,params,self_id=uid,wait_ack=True,timeout=90),95)
    def reference(expected):
        prior=rows.get(uid+":"+item["ref"])
        check(prior and prior["identity"]==row["identity"] and prior["item"]["to"]==item["to"]
              and prior["item"]["kind"] in expected and dest in prior["refs"],"not_owned")
        return prior["refs"][dest]
    if kind=="file":
        action="upload_private_file" if private else "upload_group_file"
        name=item.get("display_name",payload.name)
        check(re.fullmatch(r"[\w -]{1,100}"+re.escape(payload.suffix),name,re.I),"bad_filename")
        params.update(file=str(payload),name=name)
        if "folder_id" in item:
            params["folder_id"]=item["folder_id"]
    elif kind=="forward":
        action="send_private_forward_msg" if private else "send_group_forward_msg"
        params["messages"]=[dict(type="node",data=dict(name="钓鱼助手",uin=uid,
                            content=s if isinstance(s,list) else [s])) for s in payload]
    elif kind=="recall_message":
        action="delete_msg"
        params={"message_id":reference(("message","forward"))}
    elif kind in REMOTE:
        if kind in ("group_file_delete","group_file_permanent"):
            owned=reference(("file",))
        folder=item.get("folder_id")
        if folder:
            params["folder_id"]=folder
        listing=await call("get_group_files_by_folder" if folder else "get_group_root_files",dict(params,file_count=100))
        check(listing and listing.get("status")=="ok","unsupported")
        data=listing.get("data") or {}
        files=data.get("files",[])[:100]
        if kind=="group_file_list":
            extra["files"]=[{k:v.get(k) for k in ("file_id","file_name","file_size","dead_time")} for v in files]
            extra["folders"]=[{k:v.get(k) for k in ("folder_id","folder_name")} for v in data.get("folders",[])[:100]]
            return "submitted"
        fid=item["file_id"] if kind=="group_file_download" else owned
        file=next((f for f in files if f["file_id"]==fid),None)
        check(file and fid,"not_found")
        params.update(file_id=fid,busid=file["busid"])
        authorize(h,n,row["generation"],uid,msg,item)
        if kind=="group_file_download":
            link=await call("get_group_file_url",params)
            check(link and link.get("status")=="ok","unsupported")
            extra.update(await download(h,n,item,link["data"]["url"],int(file["file_size"])))
            return "submitted"
        check(str(file["uploader"])==uid,"not_owned")
        action="delete_group_file" if kind=="group_file_delete" else "set_group_file_permanent"
    else:
        action="send_private_msg" if private else "send_group_msg"
        parts=[]
        if item.get("reply"):
            check(msg["data"].get("message_id"),"missing_message")
            parts.append(dict(type="reply",data=dict(id=msg["data"]["message_id"])))
        if "at" in item:
            ids=[str(msg["command_sender"])] if item["at"]=="sender" else targets(h.p,uid,item["at"])
            check(ids and all(IDENT.fullmatch(x) for x in ids),"no_admin")
            parts.extend(dict(type="at",data=dict(qq=x)) for x in ids)
        params["message"]=parts+payload
    reply=await call(action,params)
    if reply is None:
        return "unknown"
    if reply.get("status")!="ok" or reply.get("retcode",0)!=0:
        return "unsupported" if kind in REMOTE or reply.get("retcode")==1404 else "failed"
    data=reply.get("data") or {}
    if isinstance(data,dict):
        ref=data.get("file_id" if kind=="file" else "message_id")
        if ref and kind in ("message","file","forward"):
            row["refs"][dest]=ref
    return "submitted"



async def run(h,n,gen,row):
    uid,item=row["uid"],row["item"]
    log=journal(h)
    rows=log.rows[n]
    extra={}
    lock=log.lanes.setdefault(uid,asyncio.Lock())
    async with lock,log.io:
        if row["status"]!="queued":
            return report(h,n,gen,uid,row)
        try:
            dests,perms=authorize(h,n,gen,uid,row["msg"],item)
            check(row["identity"]==h.config[n].get("sha256",""),"plugin_changed")
            check(dests==row["targets"],"revoked")
            check(row["expires"]>time.time(),"timeout")
            if "after" in item:
                prior=rows.get(uid+":"+item["after"])
                check(prior and prior["status"]=="submitted","dependency")
            kind=item["kind"]
            payload=None
            if kind in ("file","message","forward"):
                payload=await asyncio.to_thread(prepare,h,n,item,kind,item["to"] in PRIVATE,perms)
            if "images" in row:
                check(await asyncio.to_thread(image_stamps,h,n,item)==row["images"],"changed")
            row["generation"]=gen
            mark=h.p._UIN.set(uid)
            try:
                for dest in dests:
                    if row["results"].get(dest) in ("submitted","unknown"):
                        continue
                    check(row["expires"]>time.time(),"timeout")
                    if kind not in LOCAL and (uid in h.p._receipts or h.p._pending_charm() or
                            uid in getattr(h.p,"_bite_sending",()) or uid in getattr(h.p,"_reeling",()) or
                            (item["to"] not in PRIVATE and not h.p._profit_ready(dest))):
                        row.update(status="queued",reason="game_busy",due=time.time()+2)
                        await log.flush(n)
                        return row
                    if kind=="file":
                        check(stamp(local_path(h,n,"attachments",payload.name,64*MIB))==row["stamp"],"changed")
                    row.update(status="sending",reason="sending")
                    await log.flush(n)
                    check(authorize(h,n,gen,uid,row["msg"],item)[0]==dests,"revoked")
                    try:
                        outcome=await submit(h,n,row,dest,payload,rows,extra)
                    except Rejected:
                        raise
                    except Exception:
                        outcome="unknown"
                    row["results"][dest]=outcome
                    if outcome=="submitted" and item["to"] not in PRIVATE and kind in ("message","forward","file"):
                        h.p._state["last_send_ts"]=time.time()
                    if dest!=dests[-1]:
                        await asyncio.sleep(1)
            finally:
                h.p._UIN.reset(mark)
            results=list(row["results"].values())
            reason=next((x for x in results if x!="submitted"),"ok")
            attempt=row.get("attempt",0)
            if set(results).issubset({"submitted","failed","offline"}) and reason!="ok" and attempt<item.get("retries",0):
                row.update(status="queued",reason=reason,due=time.time()+5*2**attempt,attempt=attempt+1)
                await log.flush(n)
                return row
        except asyncio.CancelledError:
            if row["status"]=="sending":
                row.update(status="unknown",reason="interrupted")
                await log.flush(n)
            raise
        except Exception as e:
            reason=str(e) if isinstance(e,Rejected) else "invalid_or_missing"
        status=("submitted" if reason=="ok" else "partial" if "submitted" in row["results"].values()
                else reason if reason in ("timeout","unknown") else "failed")
        row.update(status=status,reason=reason)
        await log.flush(n)
        return report(h,n,gen,uid,row,**extra)


async def deliver(h,n,gen,msg,item):
    if "kind" not in item and n=="rare_books":
        token=msg.get("job",{}).get("token")
        if not valid_id(token) or not token.startswith((msg["uid"] or str(item.get("uid","")))+"-") or item.get("to")!="admins":
            return {"status":"failed","reason":"invalid"}
        item=dict(item,kind="forward",delivery_id=token)
        msg=dict(msg,_legacy_album=True)
    row=await enqueue(h,n,gen,msg,item)
    if "targets" in row and row["due"]<=time.time():
        return await run(h,n,gen,row)
    return row


async def pump(h):
    if "on_account_added" in h.subs or "on_daily_reset" in h.subs:
        current=set(h.p._all_uins())
        today=time.strftime("%Y-%m-%d")
        for name in h.subs.get("on_account_added",()):
            accounts=set(h.config[name]["accounts"]) & current
            if not hasattr(h,"_added_accounts"):
                h._added_accounts={}
            for uid in accounts-h._added_accounts.get(name,accounts):
                h.emit("on_account_added",uid,name)
            h._added_accounts[name]=accounts
        if today!=getattr(h,"_delivery_day",today):
            for uid in current:
                h.emit("on_daily_reset",uid,date=today)
        h._delivery_day=today
    gen=h.generation
    ready=[]
    for name in h.engine.v5:
        if "background_task" not in h.entries[name]["permissions"] or not h.live(name,gen):
            continue
        log=journal(h)
        rows=await log.read(name)
        for key,row in rows.items():
            if row["status"]!="queued" or row["due"]>time.time() or (name,key) in log.running:
                continue
            item=row["item"]
            if "after" in item and rows.get(row["uid"]+":"+item["after"],{}).get("status") in ("queued","sending") and row["expires"]>time.time():
                continue
            ready.append((-item.get("priority",500),row["created"],name,key,row))
    busy=set()
    for _,_,name,key,row in sorted(ready):
        if len(h.outgoing)>=16 or row["uid"] in busy or log.lanes.get(row["uid"],asyncio.Lock()).locked():
            continue
        busy.add(row["uid"])
        log.running.add((name,key))
        async def work(n=name,k=key,r=row):
            try:
                await run(h,n,gen,r)
            except Exception as exc:
                h.note(n,"投递失败 "+type(exc).__name__)
            finally:
                log.running.discard((n,k))
        t=asyncio.create_task(work())
        h.outgoing.add(t)
        t.add_done_callback(h.outgoing.discard)
