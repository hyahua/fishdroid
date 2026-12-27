import linux,asyncio,tempfile,subprocess,os
from pathlib import Path
from app.main import Main
from app import anchor,ocr
assert Main.VERSION=='7.1.1'
assert anchor.runtime_ok()[0],anchor.runtime_ok()
q=anchor.detect_qq()
assert q and (q/'wrapper.node').is_file()
print('QQ',q,'Node',subprocess.check_output([anchor.NODE_BIN,'--version']).decode())
with tempfile.TemporaryDirectory() as td:
 anchor.HOMES_DIR=Path(td)
 anchor.install_home('10001')
 anchor.write_config('10001',app_dir=q,http_port=3000,ws_port=3001,hub_url='ws://127.0.0.1:3002',hub_token='test')
 assert anchor.read_config('10001')['host']=='127.0.0.1'
 h=anchor.home_dir('10001')
 for f in ['standalone.cjs','lib.cjs','onebot.cjs']:
  subprocess.run([anchor.NODE_BIN,'--check',h/f],check=True)
 assert (h/'qqshim.so').is_file()
 print('isolated account OK')
text,boxes=asyncio.run(ocr.recognize('test-ocr.png'))
assert boxes and len(text)>3
print('OCR OK',len(boxes),len(text))
