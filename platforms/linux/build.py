import hashlib,sys,zipfile,json,re
from pathlib import Path
base=Path(__file__).resolve().parent
import argparse
parser=argparse.ArgumentParser()
parser.add_argument('inputs',type=Path,help='directory containing base.zip, protocol-v2/, hotfix/, qqshim.so, LICENSE, USAGE.md and test-ocr.png')
parser.add_argument('out',type=Path)
args=parser.parse_args()
local=args.inputs.resolve()
if not __debug__:raise RuntimeError('Run with assertions enabled')
for name,digest in [('base.zip','c78fca5f7ad569561a44d66cfae51af4d92c6bfd6b07239c4009faad4972ddfb'),('qqshim.so','fb5d0401cbdc7bce97256a8c80a8f03d8c91849683fcedb311792bbe99787d97')]:
 if hashlib.sha256((local/name).read_bytes()).hexdigest()!=digest:raise ValueError(name)
args.out.mkdir(parents=True,exist_ok=True)
repo=base.parents[1]
sys.path.insert(0,str(repo))
from app.cloud_update import verify_signature,select_package
files={}
def add(path):
 with zipfile.ZipFile(path) as z:
  for n in z.namelist():
   if '..' in Path(n).parts or '\\' in n:raise ValueError(n)
   if not n.startswith(('fish-new/app/','fish-new/web/')) or n.endswith('/'):continue
   path=n.removeprefix('fish-new/')
   if re.search(r'_7_0_4\.py$',path):continue
   files[path]=z.read(n)
add(local/'base.zip')
rel=local/'hotfix'
raw=(rel/'update.json').read_bytes()
verify_signature(raw,(rel/'update.sig').read_bytes())
spec=select_package(raw,'android','7.0.4','v7.1.1',47)
pack=rel/spec['name']
assert hashlib.sha256(pack.read_bytes()).hexdigest()==spec['sha256']
add(pack)
proto=local/'protocol-v2'
raw=(proto/'component.json').read_bytes()
verify_signature(raw,(proto/'component.sig').read_bytes())
pack=proto/'protocol-v2-android.zip'
assert hashlib.sha256(pack.read_bytes()).hexdigest().encode() in raw
with zipfile.ZipFile(pack) as z:
 for n in z.namelist():
  if not n.endswith('/'):files['anchor-runtime/anchor/'+n]=z.read(n)
files["anchor-runtime/qqshim.so"]=(local/'qqshim.so').read_bytes()
for name in ('LICENSE','USAGE.md','LICENSE-node.txt','THIRD-PARTY-NOTICES.md'):
 files['anchor-runtime/'+name]=(local/name).read_bytes()
def patch(name,old,new):
 s=files[name].decode()
 assert s.count(old)==1,(name,old)
 files[name]=s.replace(old,new).encode()
patch('app/anchor.py','"/opt/QQ",','str(ROOT / "qq/opt/QQ"), "/opt/QQ",')
patch('app/run.py','    stop = asyncio.Event()', '''    stop = asyncio.Event()
    import signal
    for sig in (signal.SIGTERM,signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig,stop.set)''')
patch('app/run.py','    from app.main import Main\n\n    entries', '''    plugin_conf.update(webui_host="0.0.0.0",webui_port=6190,webui_enable=True)
    from app.main import Main

    entries''')
patch('app/main.py','            runner = web.AppRunner(app)','''            from app.linux_access import secure
            ssl_ctx = secure(app)
            runner = web.AppRunner(app,access_log=None)''')
patch('app/main.py','                site = web.TCPSite(runner, self.webui_host, self.webui_port)','''                site = web.TCPSite(runner, self.webui_host, self.webui_port, ssl_context=ssl_ctx)
                await web.TCPSite(runner, "127.0.0.1", 6191).start()''')
patch('app/main.py','控制台已启动: http://','控制台已启动: https://')
files['app/loop.py']=(repo/'app/loop.py').read_bytes()
files['app/linux_access.py']=(base/'linux_access.py').read_bytes()
for n in ['linux.py','fishauto.service','install.sh','test.py']:
 files[n]=(base/n).read_bytes()
files['test-ocr.png']=(local/'test-ocr.png').read_bytes()
with zipfile.ZipFile(args.out/'fishauto-linux-7.1.1.zip','w',zipfile.ZIP_DEFLATED) as z:
 for k,v in files.items():
  if not k.startswith(('app/','web/','anchor-runtime/')) and '/' in k:raise ValueError(k)
  if Path(k).name in ('standalone.json','plugin.json','config.json','state.json') or k.endswith(('.log','.pem','.key','.deb')):raise ValueError(k)
  assert '..' not in Path(k).parts and not k.startswith('/')
  if k.endswith('.py'):compile(v,k,'exec')
  z.writestr(k,v)
print(len(files),hashlib.sha256((args.out/'fishauto-linux-7.1.1.zip').read_bytes()).hexdigest())
bundle=args.out/'FishAuto-7.1.1-Linux-x86_64.zip'
parts=[args.out/'fishauto-linux-7.1.1.zip',base/'python-linux.lock',base/'setup.sh',base/'README.md']
def checksum(f):
 return hashlib.sha256(f.read_bytes()).hexdigest()+'  '+f.name+'\n'
with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as z:
 for f in parts:z.write(f,f.name)
 z.writestr('SHA256SUMS',''.join(map(checksum,parts)))
bundle.with_suffix('.zip.sha256').write_bytes(checksum(bundle).encode())
print(checksum(bundle))
