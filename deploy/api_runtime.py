from botocore.exceptions import ClientError
from cloud_runtime import read_json
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from freshness import mark_freshness
from mangum import Mangum

app = FastAPI(title="Connectivity Copilot · AWS", docs_url=None, redoc_url=None)
app.add_middleware(
    CORSMiddleware, allow_origins=["https://connectivity.oscarbahamonde.com"], allow_methods=["GET"]
)


@app.get("/health")
def health():
    return {"status": "ok", "cloud_deployed": True, "storage": "s3-iceberg-athena"}


@app.get("/{name}")
def data(name: str, response: Response):
    if name not in {"diagnosis", "measurements", "agent", "overview"}:
        raise HTTPException(404)
    response.headers["Cache-Control"] = "no-store"
    try:
        if name == "overview":
            pointer = read_json("public/diagnosis.json")
            # A single atomic S3 object carries both facts and their query identity.
            try:
                analysis = read_json("public/analysis/" + pointer["query_id"] + ".json")
            except ClientError as exc:
                if exc.response["Error"]["Code"] not in {"NoSuchKey", "AccessDenied"}:
                    raise
                analysis = None
            if analysis and analysis.get("evidence_query_id") != pointer["query_id"]:
                raise ValueError("Evidence mismatch")
            return {
                "diagnosis": mark_freshness(pointer, "diagnosis"),
                "agent": mark_freshness(analysis, "agent") if analysis else None,
                "agent_status": "ready" if analysis else "pending_same_evidence",
            }
        return mark_freshness(read_json("public/" + name + ".json"), name)
    except Exception:
        raise HTTPException(503, "Evidence not available yet")


handler = Mangum(app, lifespan="off")
