"""Linux x86-64 runner. Reuse the POSIX plugin and component ABI."""
from pathlib import Path
import os,sys,asyncio,json,secrets
root=Path(__file__).resolve().parent
os.chdir(root)
sys.path.insert(0,str(root))
os.umask(0o077)
os.environ.update(FISH_CLOUD_ANDROID="1",FISH_ANDROID_APP_CODE="47",OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",ANCHOR_NO_OPEN_QR="1")
if not hasattr(asyncio,'timeout'):
 from async_timeout import timeout
 asyncio.timeout=timeout
from app.config import schema_defaults
from app import run,cloud_update
import hashlib
if not hasattr(hashlib,'file_digest'):
 from app import ocr
 def file_key(path):
  try:
   h=hashlib.sha256()
   with open(path,'rb') as f:
    for block in iter(lambda:f.read(262144),b''):
     h.update(block)
   return h.hexdigest()
  except OSError:
   return ''
 ocr._file_key=file_key
def main():
 for d in ['config','logs','data','anchor-homes','plugins']:
  (root/d).mkdir(exist_ok=True)
 conf=schema_defaults(root/'app/_conf_schema.json')
 conf.update(accounts_json="{}",cloud_mode=True,ocr_threads=1,ocr_parallel=1,webui_enable=True,webui_host="0.0.0.0",webui_port=6190,webui_token=secrets.token_urlsafe(24))
 for n,v in [('plugin',conf),('standalone',{'onebot':[]})]:
  p=root/f'config/{n}.json'
  if not p.exists():
   with p.open('x',encoding='utf8') as f:json.dump(v,f,ensure_ascii=False,indent=2)
 # Android's installation handoff requires its native launcher.
 old=cloud_update.CloudUpdater._update
 async def control(self,install):
  if install:
   self.state,self.detail='deferred','Linux 版请使用 Linux 安装包更新。'
   return
  return await old(self,False)
 cloud_update.CloudUpdater._update=control
 run.main()
if __name__=='__main__':main()
