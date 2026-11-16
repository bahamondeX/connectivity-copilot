from fastapi import FastAPI,HTTPException
from fastapi.middleware.cors import CORSMiddleware
from mangum import Mangum
from cloud_runtime import read_json
app=FastAPI(title="Connectivity Copilot · AWS",docs_url=None,redoc_url=None)
app.add_middleware(CORSMiddleware,allow_origins=["https://connectivity.oscarbahamonde.com"],allow_methods=["GET"])
@app.get("/health")
def health():return {"status":"ok","cloud_deployed":True,"storage":"s3-iceberg-athena"}
@app.get("/{name}")
def data(name:str):
    if name not in {"diagnosis","measurements","agent"}:raise HTTPException(404)
    try:return read_json("public/"+name+".json")
    except Exception:raise HTTPException(503,"Evidence not available yet")
handler=Mangum(app,lifespan="off")
