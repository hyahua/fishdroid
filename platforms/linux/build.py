import hashlib,sys,zipfile,json,re
from pathlib import Path
base=Path(__file__).resolve().parent
import argparse
parser=argparse.ArgumentParser()
parser.add_argument('inputs',type=Path,help='directory containing base.zip, protocol-v2/, hotfix/, qqshim.so, LICENSE, USAGE.md and test-ocr.png')
parser.add_argument('out',type=Path)
parser.add_argument('--hotfix',type=Path)
parser.add_argument('--cloud-only',action='store_true')
parser.add_argument('--key-file',type=Path,required=True)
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
rel=args.hotfix or local/'hotfix'
raw=(rel/'update.json').read_bytes()
verify_signature(raw,(rel/'update.sig').read_bytes())
sys.path.insert(0,str(repo/'tools'))
from build_release import engine_version
version=engine_version({"app/main.py":(repo/"app/main.py").read_bytes()})
spec=select_package(raw,'android','7.0.4','v'+version,47)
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
from integrate import integrate
integrate(files,base,patch,version)
sys.path.insert(0,str(repo/'tools'))
from build_release import signing_key,signature
key=signing_key(args.key_file)
core=args.out/f'fishauto-linux-core-{version}.zip'
with zipfile.ZipFile(core,'w',zipfile.ZIP_DEFLATED) as z:
 for k,v in files.items():
  if k.startswith(('app/','web/')) or k=='linux.py':
   z.writestr(zipfile.ZipInfo(k,(2026,1,1,0,0,0)),v,compress_type=zipfile.ZIP_DEFLATED)
spec=dict(environment="ubuntu22-amd64-v1",name=core.name,size=core.stat().st_size,sha256=hashlib.sha256(core.read_bytes()).hexdigest())
manifest=json.dumps(dict(schema=1,version=version,assets=dict(linux=spec)),sort_keys=True).encode()
(args.out/'linux.json').write_bytes(manifest)
(args.out/'linux.sig').write_bytes(signature(key,manifest))
verify_signature(manifest,(args.out/'linux.sig').read_bytes())
if args.cloud_only:sys.exit(0)
with zipfile.ZipFile(args.out/f'fishauto-linux-{version}.zip','w',zipfile.ZIP_DEFLATED) as z:
 for k,v in files.items():
  if not k.startswith(('app/','web/','anchor-runtime/')) and '/' in k:raise ValueError(k)
  if Path(k).name in ('standalone.json','plugin.json','config.json','state.json') or k.endswith(('.log','.pem','.key','.deb')):raise ValueError(k)
  assert '..' not in Path(k).parts and not k.startswith('/')
  if k.endswith('.py'):compile(v,k,'exec')
  z.writestr(k,v)
print(len(files),hashlib.sha256((args.out/f'fishauto-linux-{version}.zip').read_bytes()).hexdigest())
bundle=args.out/f'FishAuto-{version}-Linux-x86_64.zip'
parts=[args.out/f'fishauto-linux-{version}.zip',base/'python-linux.lock',base/'setup.sh',base/'upgrade.sh',base/'README.md']
def checksum(f):
 return hashlib.sha256(f.read_bytes()).hexdigest()+'  '+f.name+'\n'
with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as z:
 for f in parts:z.write(f,f.name)
 z.writestr('SHA256SUMS',''.join(map(checksum,parts)))
bundle.with_suffix('.zip.sha256').write_bytes(checksum(bundle).encode())
print(checksum(bundle))
