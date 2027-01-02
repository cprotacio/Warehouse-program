import urllib.request
import urllib.parse
import re
import os
import csv
from database import db_load_cache, db_save_to_cache

CACHE_FILE = "parts_catalog_cache.csv"

MAKE_MAP = {
    "SU": "Subaru", "GM": "Holden GM", "HO": "Honda", "BM": "BMW",
    "IA": "Isuzu", "RO": "Land Rover", "TOY": "Toyota", "HYU": "Hyundai",
    "KIA": "Kia", "MAZ": "Mazda", "FOR": "Ford",
}

def guess_make_from_part(part_num):
    cp = part_num.strip().upper()
    if re.match(r"^\d{5}-[A-Z0-9]{3}-[A-Z0-9]{3,4}$", cp):
        return "HO"
    if re.match(r"^\d{5}[A-Z]{2}\d{3,4}$", cp):
        return "SU"
    if re.match(r"^LR\d{5,7}$", cp):
        return "RO"
    if re.match(r"^\d{8}$", cp):
        return "GM"
    return ""

def load_cache():
    # Try Neon PostgreSQL first
    cache = db_load_cache()
    if cache:
        return cache
    # Fallback to local CSV if offline
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                for row in csv.reader(f):
                    if len(row) >= 2:
                        cache[row[0].strip().upper()] = row[1].strip()
        except Exception:
            pass
    return cache

def save_to_cache(part_num, desc):
    if not desc or desc == "UNKNOWN PART":
        return
    cp = part_num.strip().upper()
    clean_desc = desc.strip().upper()

    # Save to Neon PostgreSQL
    db_save_to_cache(cp, clean_desc)

    # Also save locally as offline backup
    try:
        local_cache = {}
        if os.path.exists(CACHE_FILE):
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                for row in csv.reader(f):
                    if len(row) >= 2:
                        local_cache[row[0].strip().upper()] = row[1].strip()
        if cp not in local_cache:
            with open(CACHE_FILE, "a", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow([cp, clean_desc])
    except Exception:
        pass

def _clean_title(raw_title, cp):
    t = re.sub(r"<.*?>", "", raw_title).strip()
    t = re.sub(re.escape(cp), "", t, flags=re.I)
    t = re.sub(r"\b(genuine|oem|new|for|part|parts|honda|subaru|holden|gm|acdelco|chevrolet|bmw|isuzu|land rover)\b", "", t, flags=re.I)
    t = t.split("|")[0].split(" - ")[0].split(":")[0].strip(" :;,-.")
    return " ".join(t.split())[:32].upper()

def lookup_part_info(part_num, make_code=""):
    cp = part_num.strip().upper()
    mk = make_code.strip().upper() or guess_make_from_part(cp)

    cache = load_cache()
    if cp in cache:
        return mk, cache[cp]

    brand = MAKE_MAP.get(mk, mk)
    q_enc = urllib.parse.quote(f"{brand} {cp} part".strip())
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

    endpoints = [
        (f"https://duckduckgo.com{q_enc}", r'class="result__a"[^>]*>(.*?)</a>'),
        (f"https://bing.com{q_enc}", r"<h2[^>]*><a[^>]*>(.*?)</a></h2>"),
    ]

    for url, pattern in endpoints:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=4) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            for m in re.findall(pattern, html, re.S):
                cleaned = _clean_title(m, cp)
                if len(cleaned) >= 4:
                    save_to_cache(cp, cleaned)
                    return mk, cleaned
        except Exception:
            continue

    return mk, "UNKNOWN PART"
