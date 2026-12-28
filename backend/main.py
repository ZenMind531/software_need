import json
import os
import secrets
from contextlib import asynccontextmanager
from email.parser import BytesParser
from email.policy import default
from importlib import import_module
from urllib.parse import quote, urlparse

from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, StrictBool, ValidationError
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.shared.platform import ROOT, TaskCreate, Schema, Id, Problem, db, init, uid, load, read_file
from backend.modules.b_platform.gateway import ModelIn, invoke

load_dotenv(ROOT/'.env')
DEMO = os.getenv('REQ_DEMO','1') == '1'
if DEMO and not os.getenv('REQ_DB'):
    os.environ['REQ_DB'] = str(ROOT/'var/demo.sqlite')
WEB = ROOT/'frontend/modules/b_platform'
API = '/api/v1'
SESSION = secrets.token_urlsafe(32)


@asynccontextmanager
async def lifespan(app):
    init()
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=['localhost','127.0.0.1','testserver'])


def failure(status, message, rid=None, field=None):
    data = dict(code='HTTP_'+str(status),message=message,request_id=rid or uid('Q'),retryable=status==503)
    if field:
        data['field'] = field
    return JSONResponse(data,status_code=status)


@app.exception_handler(Problem)
async def problem(request, exc):
    return failure(exc.status,str(exc),exc.request_id)


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return failure(exc.status_code,'接口未接入或请求不受支持')


@app.exception_handler(RequestValidationError)
@app.exception_handler(ValidationError)
async def invalid(request, exc):
    field = '.'.join(map(str,exc.errors()[0]['loc']))
    return failure(422,'请检查输入字段和格式',field=field)


@app.middleware('http')
async def local_only(request, call_next):
    origin = request.headers.get('origin')
    if origin and urlparse(origin).netloc != request.headers.get('host'):
        return failure(403,'禁止跨站访问')
    return await call_next(request)


def internal(request: Request):
    secret = os.getenv('INTERNAL_TOKEN','')
    if not secret or not secrets.compare_digest(request.headers.get('authorization','').encode(),
                                               ('Bearer '+secret).encode()):
        raise Problem(403,'仅限内部调用')


def authorized(request: Request):
    if request.cookies.get('req_session') != SESSION:
        internal(request)


@app.get('/')
def home():
    page = FileResponse(WEB/'index.html')
    page.set_cookie('req_session',SESSION,httponly=True,samesite='strict')
    return page


@app.get(API+'/platform')
def config():
    modules = [name for name in ('a_agent','c_analysis','d_release','e_business')
               if (WEB.parent/name/'entry.js').is_file()]
    return {'demo':DEMO,'modules':modules,'sample':json.loads((ROOT/'contracts/examples/TaskCreate.json').read_text('utf8'))}


@app.post(API+'/tasks',status_code=201)
def create(data: TaskCreate):
    for source in data.sources:
        if source.file_id:
            read_file(source.file_id)
    tid = uid('T')
    task = dict(state=dict(task_id=tid,status='ready',next_step='ingest',revision=0),
                input=data.model_dump(mode='json',exclude_none=True))
    with db() as c:
        c.execute('INSERT INTO tasks VALUES(?,0,?)',(tid,json.dumps(task)))
    return task


@app.get(API+'/tasks')
def recent():
    with db() as c:
        items = [json.loads(r[0]) for r in c.execute('SELECT body FROM tasks ORDER BY rowid DESC')]
    return [dict(title=t['input']['title'],**t['state']) for t in items]


@app.get(API+'/tasks/{task_id}')
def fetch(task_id: str):
    return load(task_id)


@app.get(API+'/tasks/{task_id}/events')
def events(task_id: str):
    load(task_id)
    with db() as c:
        return [json.loads(r[0]) for r in c.execute('SELECT body FROM events WHERE task=? ORDER BY rowid',(task_id,))]


@app.post(API+'/files',status_code=201,dependencies=[Depends(authorized)])
async def upload(request: Request):
    mime = request.headers.get('content-type','')
    if not mime.lower().startswith('multipart/form-data;'):
        raise Problem(422,'需要 multipart/form-data')
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body)>21*1024*1024:
            raise Problem(400,'文件上限为 20 MB')
    msg = BytesParser(policy=default).parsebytes(b'Content-Type: '+mime.encode()+b'\r\n\r\n'+bytes(body))
    parts = list(msg.iter_parts())
    if len(parts)!=1 or parts[0].get_param('name',header='content-disposition')!='file':
        raise Problem(422,'请用 file 上传一个文件')
    part = parts[0]
    name = part.get_filename() or ''
    blob = part.get_payload(decode=True)
    if not name.strip() or any(x in name for x in ('/','\\',':','\0','\r','\n')) or name in ('.','..'):
        raise Problem(400,'文件名无效')
    if not blob or len(blob)>20*1024*1024:
        raise Problem(400,'文件为空或超过 20 MB')
    fid = uid('F')
    with db() as c:
        c.execute('INSERT INTO files VALUES(?,?,?,?)',(fid,name,part.get_content_type(),blob))
    return dict(file_id=fid,name=name,media_type=part.get_content_type())


@app.get(API+'/files/{file_id}',dependencies=[Depends(authorized)])
def download(file_id: str):
    name,mime,blob = read_file(file_id)
    return Response(blob,media_type='application/octet-stream',
                    headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(name),
                             'X-Content-Type-Options':'nosniff'})


@app.post(API+'/model/invoke',dependencies=[Depends(internal)])
def model(data: ModelIn):
    return invoke(data)


class Submission(Schema):
    batch_id: Id
    row: int = Field(ge=2,strict=True)
    copy_text: str = Field(min_length=50,max_length=65)
    authorized: StrictBool


@app.post(API+'/sandbox/submissions')
def submit(data: Submission):
    if not data.authorized:
        raise Problem(403,'尚未授权')
    rid = uid('R')
    with db() as c:
        c.execute('INSERT OR IGNORE INTO receipts VALUES(?,?,?,?)',(data.batch_id,data.row,data.copy_text,rid))
        copy,stored = c.execute('SELECT copy,id FROM receipts WHERE batch=? AND rownum=?',
                                (data.batch_id,data.row)).fetchone()
        if copy != data.copy_text:
            raise Problem(409,'同一批次的这一行已有不同内容')
    return dict(receipt_id=stored,duplicate=stored!=rid)


if DEMO:
    from backend.modules.b_platform.demo import router
    app.include_router(router,prefix=API)
for module in filter(None,os.getenv('REQ_ROUTERS','').split(',')):
    app.include_router(import_module(module.strip()).router,prefix=API)
app.mount('/ui',StaticFiles(directory=ROOT/'frontend'),name='ui')
