from fastapi import FastAPI,HTTPException,Response
from fastapi.middleware.cors import CORSMiddleware
from mangum import Mangum
from cloud_runtime import read_json
from freshness import mark_freshness
app=FastAPI(title="Connectivity Copilot · AWS",docs_url=None,redoc_url=None)
app.add_middleware(CORSMiddleware,allow_origins=["https://connectivity.oscarbahamonde.com"],allow_methods=["GET"])
@app.get("/health")
def health():return {"status":"ok","cloud_deployed":True,"storage":"s3-iceberg-athena"}
@app.get("/{name}")
def data(name:str,response:Response):
    if name not in {"diagnosis","measurements","agent"}:raise HTTPException(404)
    response.headers["Cache-Control"]="no-store"
    try:return mark_freshness(read_json("public/"+name+".json"),name)
    except Exception:raise HTTPException(503,"Evidence not available yet")
handler=Mangum(app,lifespan="off")
