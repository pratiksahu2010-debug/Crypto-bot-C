import hashlib, hmac
from urllib.parse import urlencode
from config import settings

VALID={"good","early","late","bad"}
def signature(signal_id: str, value: str) -> str:
    if not settings.feedback_secret: raise RuntimeError("FEEDBACK_SECRET is not configured")
    msg=f"{signal_id}:{value}".encode()
    return hmac.new(settings.feedback_secret.encode(),msg,hashlib.sha256).hexdigest()
def feedback_url(base: str, signal_id: str, value: str) -> str:
    return f"{base}/fb?"+urlencode({"sid":signal_id,"v":value,"sig":signature(signal_id,value)})
def verify(signal_id: str, value: str, sig: str) -> bool:
    return value in VALID and hmac.compare_digest(signature(signal_id,value),sig)
