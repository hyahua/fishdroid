import ssl,secrets,time
from aiohttp import web
from pathlib import Path
def secure(app):
 from .linux_ops import stats
 async def monitor(request):
  return web.json_response(dict(stats))
 app.router.add_get('/api/linux/metrics',monitor)
 ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
 ctx.minimum_version=ssl.TLSVersion.TLSv1_2
 ctx.load_cert_chain('/etc/fishauto/tls.crt','/etc/fishauto/tls.key')
 import hashlib,hmac
 session_key=secrets.token_bytes(32)
 def page_cookie(token,secure):
  return hmac.new(session_key,(str(secure)+":"+token).encode(),hashlib.sha256).hexdigest()
 bad={}
 @web.middleware
 async def gate(request,handler):
  if not request.secure and request.remote!='127.0.0.1':
   raise web.HTTPForbidden()
  if request.method not in ('GET','HEAD') and request.headers.get('Origin') not in (None,request.scheme+'://'+request.host):
   raise web.HTTPForbidden()
  if request.path=='/':
   return web.Response(text="""<!doctype html><html lang="zh"><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>FishAuto Linux</title>
<style>body{background:#edf4f8;font:16px system-ui;color:#123452;margin:0}main{background:white;max-width:340px;margin:16vh auto;padding:32px;border-radius:16px;box-shadow:0 12px 40px #17325d14}input,button{font:inherit;box-sizing:border-box;padding:12px;width:100%;border:1px solid #bdd1df;border-radius:8px;margin:8px 0}button{color:white;background:#1068ba;cursor:pointer}small{color:#546d88}</style>
<main><small>FishAuto · Linux 8.0.7</small><h2>打开钓鱼控制台</h2><form><label>访问 Token<input type=password required autocomplete=current-password></label><button>进入控制台</button></form><p></p></main>
<script>const el=document.querySelector("input"),msg=document.querySelector("p");async function enter(t){try{let r=await fetch("/api/status?light=1",{headers:{"X-Token":t,"X-Console-Login":"1"}});if(!r.ok){msg.textContent=r.status===429?"尝试过多，请稍后重试":"请检查访问 Token";return}localStorage.setItem("fishing.token",t);const id=r.headers.get("X-Fish-UI");location.replace(id?"/custom/"+encodeURIComponent(id)+"/?token="+encodeURIComponent(t):"/ui-12.html#overview")}catch{msg.textContent="连接失败，请重试"}}document.querySelector("form").onsubmit=e=>{e.preventDefault();enter(el.value.trim())};let t=localStorage.getItem("fishing.token");if(t)enter(t)</script></html>""",content_type='text/html',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
  if request.path.startswith('/api/'):
   now=time.monotonic()
   ip=request.remote
   ts,n=bad.get(ip,(now,0))
   if now-ts>=60:ts,n=now,0
   token=str(request.app['plugin']._get('webui_token','') or '').strip()
   supplied=request.query.get('token') or request.headers.get('X-Token','')
   if not token or not supplied or not secrets.compare_digest(token.encode(),supplied.encode()):
    if len(bad)>4096:bad.clear()
    bad[ip]=(ts,n+1)
    if n>=12:raise web.HTTPTooManyRequests()
    return web.json_response({'ok':False,'error':'需要访问 Token'},status=403)
   bad.pop(ip,None)
   if request.path=="/api/status" and request.method=="GET" and request.headers.get("X-Console-Login")=="1":
    result=await handler(request)
    if result.status==200:
     from .webui.ui_api import _active, ID_RE, CUSTOM_DIR
     active = _active()
     if ID_RE.fullmatch(active) and (CUSTOM_DIR / active / "index.html").is_file():
      result.headers["X-Fish-UI"] = active
     result.set_cookie("fish_page",page_cookie(token,request.secure),httponly=True,secure=request.secure,samesite="Strict",max_age=43200,path="/")
    return result
  if request.path in ("/ui-12.html","/accounts","/ui-manager","/update") and request.method in ("GET","HEAD") and not (request.query.get("token") or request.headers.get("X-Token")):
   token=str(request.app["plugin"]._get("webui_token","") or "").strip()
   if not token or not secrets.compare_digest(request.cookies.get("fish_page","").encode(),page_cookie(token,request.secure).encode()):
    raise web.HTTPFound("/")
   request=request.clone(headers={**request.headers,"X-Token":token})
  return await handler(request)
 app.middlewares.insert(0,gate)
 async def headers(req,resp):
  resp.headers['Referrer-Policy']='no-referrer'
  resp.headers['X-Content-Type-Options']='nosniff'
  if req.path.startswith('/api/'):resp.headers['Cache-Control']='no-store'
 app.on_response_prepare.append(headers)
 return ctx
