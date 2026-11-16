"""Deployed AWS collector, cached read API, and bounded evidence tool."""
import hashlib, http.client, ipaddress, json, os, socket, ssl, time, uuid
from datetime import datetime, timezone
import boto3
from http_semantics import classify_http, is_redirect
from botocore.config import Config
from botocore.exceptions import ClientError

REGION=os.environ.get("AWS_REGION","us-east-1")
BUCKET=os.environ["LAKE_BUCKET"]
CONFIG=Config(retries={"mode":"adaptive","total_max_attempts":3},connect_timeout=5,read_timeout=90)
s3=boto3.client("s3",region_name=REGION,config=CONFIG)
athena=boto3.client("athena",region_name=REGION,config=CONFIG)
TARGETS=("oscarbahamonde.com","voz.oscarbahamonde.com")


def read_json(key):
    with s3.get_object(Bucket=BUCKET,Key=key)["Body"] as body:return json.load(body)


def put_json(key,data):
    s3.put_object(Bucket=BUCKET,Key=key,Body=json.dumps(data,default=str).encode(),ContentType="application/json")


def query(sql,token=None):
    params={"QueryString":sql,"WorkGroup":"connectivity-copilot"}
    if token:params["ClientRequestToken"]=token
    q=athena.start_query_execution(**params)["QueryExecutionId"]
    for _ in range(60):
        execution=athena.get_query_execution(QueryExecutionId=q)["QueryExecution"]
        state=execution["Status"]["State"]
        if state=="SUCCEEDED":return q,execution.get("Statistics",{})
        if state in ("FAILED","CANCELLED"):raise RuntimeError(json.dumps({"query_id":q,"status":execution["Status"]}))
        time.sleep(1)
    raise TimeoutError("Athena query still running: "+q)


def fetch_rows(q):
    result=athena.get_query_results(QueryExecutionId=q,MaxResults=501)
    values=result["ResultSet"]["Rows"]
    names=[v.get("VarCharValue","") for v in values[0]["Data"]] if values else []
    rows=[]
    numeric={"http_status","dns_ms","tcp_ms","tls_ms","post_tls_ttfb_ms","total_ms","end_to_end_ms"}
    for raw in values[1:]:
        row={k:v.get("VarCharValue") for k,v in zip(names,raw["Data"])}
        for k in numeric:
            if row.get(k) is not None:row[k]=float(row[k])
        row["observed_at"]=row["observed_at"].replace(" ","T")+"+00:00"
        rows.append(row)
    return rows


def probe(host,run_id):
    if host not in TARGETS:raise ValueError("Target not authorized")
    row={"id":str(uuid.uuid5(uuid.NAMESPACE_URL,run_id+host)),"observed_at":datetime.now(timezone.utc).isoformat(),"target":"https://"+host+"/","vantage":REGION,"source":"aws_lambda_https","mode":"live","status":"incomplete","error":None,"http_status":None,"dns_ms":None,"tcp_ms":None,"tls_ms":None,"post_tls_ttfb_ms":None,"total_ms":None,"end_to_end_ms":None,"selected_ip":None}
    sock=None; secured=None
    start=time.perf_counter()
    try:
        # Lambda hard timeout is the outer DNS bound. IP is pinned for the connection.
        answers=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
        addresses={v[4][0] for v in answers}
        if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):raise ValueError("Non-public DNS answer")
        row["dns_ms"]=(time.perf_counter()-start)*1000
        answer=next((v for v in answers if v[0]==socket.AF_INET),answers[0])
        row["selected_ip"]=answer[4][0]
        transfer_start=time.perf_counter()
        sock=socket.socket(answer[0],socket.SOCK_STREAM);sock.settimeout(8)
        sock.connect(answer[4]);connected=time.perf_counter()
        row["tcp_ms"]=(connected-transfer_start)*1000
        secured=ssl.create_default_context().wrap_socket(sock,server_hostname=host)
        tls_done=time.perf_counter();row["tls_ms"]=(tls_done-connected)*1000
        secured.sendall(("GET / HTTP/1.1\r\nHost: "+host+"\r\nUser-Agent: ConnectivityCopilot/0.2\r\nConnection: close\r\n\r\n").encode())
        response=http.client.HTTPResponse(secured);response.begin()
        row["post_tls_ttfb_ms"]=(time.perf_counter()-tls_done)*1000
        # Bound body consumption; never persist body, cookies, or headers.
        body=response.read(1048577)
        if len(body)>1048576:raise ValueError("Response too large")
        finished=time.perf_counter()
        row.update(http_status=response.status,status=classify_http(response.status),total_ms=(finished-transfer_start)*1000,end_to_end_ms=(finished-start)*1000)
        # Backend uses response-header completion, not a wire-level first-byte instrument.
    except (OSError,ValueError,http.client.HTTPException) as exc:
        row.update(status="error",error=type(exc).__name__)
    finally:
        if secured:secured.close()
        elif sock:sock.close()
    return row


def literal(v,key):
    if v is None:return "NULL"
    if key=="observed_at":return "TIMESTAMP '"+datetime.fromisoformat(v).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]+"'"
    if isinstance(v,(int,float)):return str(v)
    return "'"+str(v).replace("'","''")+"'"


def collect(event,context):
    if event.get("action")=="analyze":
        return analyze(event,context)
    from copilot.diagnosis import diagnose
    run=str(event.get("id") or event.get("time") or uuid.uuid4())
    batch=hashlib.sha256(run.encode()).hexdigest()
    key="raw/measurements/"+batch+".json"
    try:rows=read_json(key)
    except s3.exceptions.NoSuchKey:
        rows=[probe(host,run) for host in TARGETS];put_json(key,rows)
    columns=list(rows[0])
    vals=",".join("("+",".join(literal(row[k],k) for k in columns)+")" for row in rows)
    sql="MERGE INTO connectivity_copilot.measurements t USING (VALUES "+vals+") s("+",".join(columns)+") ON t.id=s.id WHEN NOT MATCHED THEN INSERT ("+",".join(columns)+") VALUES ("+",".join("s."+k for k in columns)+")"
    merge,merge_stats=query(sql,hashlib.sha256(("merge-v1"+batch).encode()).hexdigest())
    result=tool({"hours":24},context)
    report=diagnose([{**row,"status":"ok"} if row.get("status")=="redirect" else row for row in result["items"]])
    for fact in report["facts"]:
        fact["redirect_responses"]=sum(is_redirect(row) for row in result["items"] if all(row[k]==fact[k] for k in ("target","vantage","mode")))
    report.update(generated_at=datetime.now(timezone.utc).isoformat(),query_id=result["query_id"],ingestion_query_id=merge,query_statistics=result["statistics"],storage="s3-iceberg-athena",cloud_deployed=True)
    report["limitations"].append("AWS probe post_tls_ttfb_ms measures completion of HTTP response headers; this is not wire-level first-byte timing.")
    report["limitations"].append("HTTP 3xx is a first-hop redirect response. Redirects are not followed: destination reachability, final page and user flow are not verified, including historical 3xx rows marked ok.")
    put_json("public/measurements.json",result)
    put_json("public/diagnosis.json",report)
    return {"rows_in_batch":len(rows),"merge_query_id":merge,"read_query_id":result["query_id"],"batch":batch}


def analyze(event,context):
    runtime="arn:aws:bedrock-agentcore:us-east-1:414135856271:runtime/connectivity_copilot-335t2IFSMl"
    client=boto3.client("bedrock-agentcore",region_name="us-east-1",config=CONFIG)
    response=client.invoke_agent_runtime(agentRuntimeArn=runtime,qualifier="DEFAULT",runtimeSessionId=str(uuid.uuid4()),payload=json.dumps({"question":"Resume el estado observado y sus limitaciones en español. Cita la consulta y el intervalo real de evidencia."}).encode())
    with response["response"] as body:analysis=json.loads(body.read())
    if analysis.get("status")!="ok" or not analysis.get("evidence_query_id"):
        raise ValueError("Agent did not return evidence provenance")
    put_json("public/agent.json",analysis)
    return {"status":"ok","evidence_query_id":analysis["evidence_query_id"],"sample_count":analysis["sample_count"]}


def tool(event,context):
    hours=event.get("hours",24)
    if type(hours) is not int or not 1<=hours<=168:raise ValueError("hours must be 1..168")
    q,stats=query("SELECT * FROM connectivity_copilot.measurements WHERE observed_at >= current_timestamp - INTERVAL '"+str(hours)+"' HOUR ORDER BY observed_at DESC LIMIT 500")
    rows=fetch_rows(q)
    return {"items":rows,"query_id":q,"statistics":stats,"window_hours":hours,"limit":500,"truncated_possible":len(rows)==500,"generated_at":datetime.now(timezone.utc).isoformat()}
