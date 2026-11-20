"""vision.py - Computer vision ticket verification (stretch goal B). Pure CODE, no AI.

Pipeline for an uploaded ticket screenshot:
 1. Decode the image (OpenCV). Not an image -> "unreadable".
 2. Quality check: blur (variance of the Laplacian) and brightness, so we can tell the
    student WHY a scan failed ("too blurry, retake it").
 3. Read the QR code (cv2.QRCodeDetector) on several pre-processed versions of the image
    (grey, 2x upscale, Otsu threshold, sharpened). Falls back to the 1-D barcode detector.
 4. Verify the code in CODE: HMAC signature (forged?), tickets table (unknown / already used),
    ticket_uploads table (same ticket listed by a different seller = duplicate).
 5. Perceptual hash (dHash) of the screenshot: the same picture re-posted by another seller is flagged.
 6. Draw the detected QR outline on the image so the dashboard can show what the CV saw.
Unreadable never blocks: the guard turns it into HOLD_FOR_CONFIRMATION.
"""
import base64
import hashlib
import hmac
import re

import cv2
import numpy as np

import config
from src import db

CODE_RE = re.compile(r"^(FRF26-\d{4})-([A-F0-9]{6})$")


def dhash(gray):
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return "%016x" % int("".join("1" if b else "0" for b in bits), 2)


def hamming(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def _variants(img):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    yield "original", img, 1.0
    yield "grey", gray, 1.0
    up = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    yield "upscaled x2", up, 2.0
    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    yield "otsu threshold", otsu, 1.0
    sharp = cv2.filter2D(gray, -1, np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]]))
    yield "sharpened", sharp, 1.0


def read_code(img):
    """Return (text, points, method) or (None, None, None)."""
    det = cv2.QRCodeDetector()
    for name, variant, scale in _variants(img):
        try:
            text, pts, _ = det.detectAndDecode(variant)
        except cv2.error:
            continue
        if text:
            return text, (pts / scale if pts is not None else None), f"QR via {name}"
    if hasattr(cv2, "barcode"):
        try:
            text, pts, _ = cv2.barcode.BarcodeDetector().detectAndDecode(img)
            if text:
                return text, pts, "1-D barcode"
        except Exception:
            pass
    return None, None, None


def verify_ticket_image(image_bytes, seller=None, record=True):
    out = {"status": "unreadable", "code": None, "event": None, "seat": None, "owner": None,
           "flags": [], "method": None, "annotated": None}
    arr = np.frombuffer(image_bytes or b"", np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR) if arr.size else None
    if img is None:
        out["flags"].append("file is not a readable image")
        return out
    if max(img.shape[:2]) > 2000:  # keep processing fast
        f = 2000 / max(img.shape[:2])
        img = cv2.resize(img, None, fx=f, fy=f)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out["blur_score"] = round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 1)
    out["brightness"] = round(float(gray.mean()), 1)
    out["image_hash"] = dhash(gray)
    if out["blur_score"] < 60:
        out["flags"].append(f"image looks blurry (sharpness {out['blur_score']} < 60)")
    if out["brightness"] < 35 or out["brightness"] > 235:
        out["flags"].append("image is too dark or too bright")

    text, pts, method = read_code(img)
    annotated = img.copy()
    if not text:
        out["flags"].append("no QR or barcode could be read: ask the seller for a clearer screenshot")
        cv2.putText(annotated, "UNREADABLE", (20, 50), cv2.FONT_HERSHEY_DUPLEX, 1.4, (0, 0, 255), 3)
        out["annotated"] = _to_data_uri(annotated)
        return out
    out["method"], out["code"] = method, text[:80]
    if pts is not None:
        p = np.int32(pts).reshape(-1, 2)
        cv2.polylines(annotated, [p], True, (80, 255, 80), 4)
        cv2.putText(annotated, "QR FOUND", (int(p[:, 0].min()), max(25, int(p[:, 1].min()) - 10)),
                    cv2.FONT_HERSHEY_DUPLEX, 0.8, (80, 255, 80), 2)

    conn = db.connect()
    try:
        m = CODE_RE.match(text.strip())
        if not m:
            out["status"] = "unknown"
            out["flags"].append("code is not in the PocketPay ticket format")
        else:
            tid, sig = m.groups()
            good = hmac.new(config.TICKET_SIGNING_SECRET.encode(), tid.encode(), "sha256").hexdigest()[:6].upper()
            t = db.row(conn, "SELECT * FROM tickets WHERE code=?", tid)
            if not hmac.compare_digest(sig, good):
                out["status"] = "forged"
                out["flags"].append("signature does not match: this QR was not issued by the box office")
            elif not t:
                out["status"] = "unknown"
                out["flags"].append("ticket id not found in the box-office records")
            else:
                out.update(event=t["event"], seat=t["seat"], owner=t["owner_handle"])
                if t["status"] == "used":
                    out["status"] = "already_used"
                    out["flags"].append("this ticket was already scanned at the gate")
                else:
                    others = db.rows(conn, "SELECT DISTINCT seller FROM ticket_uploads WHERE code=? AND seller IS NOT NULL"
                                     " AND seller != ?", text.strip(), seller or "")
                    # duplicate = someone who is NOT the owner is selling a ticket another seller already listed
                    if seller and others and seller != t["owner_handle"]:
                        out["status"] = "duplicate"
                        out["flags"].append(f"same ticket is also being sold by {others[0]['seller']}")
                    else:
                        out["status"] = "valid"
        # perceptual hash: same screenshot posted by another seller?
        for u in db.rows(conn, "SELECT image_hash, seller FROM ticket_uploads WHERE image_hash != 'seeded'"):
            if seller and u["seller"] and u["seller"] != seller and hamming(u["image_hash"], out["image_hash"]) <= 5:
                out["flags"].append(f"this exact screenshot was already posted by {u['seller']}")
                break
        if record:
            with conn:
                conn.execute("INSERT INTO ticket_uploads (image_hash, code, seller, ts) VALUES (?,?,?,?)",
                             (out["image_hash"], text.strip(), seller, db.now_iso()))
    finally:
        conn.close()
    color = (80, 255, 80) if out["status"] == "valid" else (0, 80, 255)
    cv2.putText(annotated, out["status"].upper(), (20, annotated.shape[0] - 20), cv2.FONT_HERSHEY_DUPLEX, 1.1, color, 3)
    out["annotated"] = _to_data_uri(annotated)
    return out


def _to_data_uri(img):
    ok, buf = cv2.imencode(".png", img)
    return "data:image/png;base64," + base64.b64encode(buf).decode() if ok else None


def verify_ticket_file(fname, seller=None, record=True):
    path = (config.TICKETS_DIR / fname).resolve()
    if config.TICKETS_DIR.resolve() not in path.parents or not path.exists():
        return {"status": "unreadable", "flags": ["ticket file not found"], "code": None, "owner": None}
    return verify_ticket_image(path.read_bytes(), seller=seller, record=record)
