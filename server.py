#!/usr/bin/env python

import html
import json
import mimetypes
import re
import socket
import threading
import urllib.error
import urllib.request
from datetime import datetime, time, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
IMAGES_DIR = BASE_DIR / "images"
CSS_FILE = BASE_DIR / "style.css"
JSON_FILE = DATA_DIR / "gel-des-avoirs.json"
OLD_JSON_FILE = DATA_DIR / "gel-des-avoirs.json.old"
TMP_JSON_FILE = DATA_DIR / "gel-des-avoirs.json.tmp"
CONFIG_FILE = BASE_DIR / "config.json"

DEFAULT_DOWNLOAD_URL = (
    "https://gels-avoirs.dgtresor.gouv.fr/ApiPublic/api/v1/publication/"
    "derniere-publication-fichier-json"
)
DEFAULT_PORT = 8080
DEFAULT_CONFIG = {
    "update_time": "06:30",
    "timeout_seconds": 30,
    "download_url": DEFAULT_DOWNLOAD_URL,
    "port": DEFAULT_PORT,
}

DEFAULT_CSS = """body {
    font-family: system-ui, sans-serif;
    background-color: #f7f3eb;
    color: #1f1f1f;
    max-width: 1120px;
    margin: 0 auto 2rem auto;
    padding: 0 1rem 1rem 1rem;
}

.banner {
    width: 100%;
    height: 100px;
    object-fit: cover;
    display: block;
    margin-bottom: 1.25rem;
}

.alert-failed {
    color: #9b1c1c;
    background: #fdf2f2;
    border: 1px solid #f8b4b4;
    padding: 0.45rem 0.75rem;
    border-radius: 4px;
    margin-bottom: 1rem;
}

.meta {
    color: #555;
    margin-bottom: 1.5rem;
}

form {
    margin-bottom: 1.5rem;
    display: flex;
    gap: 0.5rem;
}

input[type="text"] {
    flex: 1;
    padding: 0.5rem;
    font-size: 1rem;
    background: #fffdf9;
    border: 1px solid #c5bcae;
    border-radius: 4px;
}

button, .btn {
    display: inline-block;
    padding: 0.45rem 0.9rem;
    font-size: 0.95rem;
    cursor: pointer;
    text-decoration: none;
    border: 1px solid #888;
    background: #efeae0;
    color: #111;
    border-radius: 4px;
}

button:hover, .btn:hover {
    background: #e4ddd0;
}

table {
    width: 100%;
    border-collapse: collapse;
    margin-top: 1rem;
    background: #fffdf9;
}

th, td {
    border: 1px solid #d4ccc0;
    padding: 0.5rem 0.75rem;
    text-align: left;
    vertical-align: top;
    white-space: pre-line;
}

th {
    background: #efeae0;
    width: 22%;
}

thead th {
    width: auto;
}

.toolbar {
    margin-bottom: 1rem;
}

.no-result {
    padding: 1rem;
    border: 1px solid #d4ccc0;
    background: #fffdf9;
    border-radius: 4px;
}
"""

HOST = "0.0.0.0"

MOIS_FR = {
    1: "janvier",
    2: "février",
    3: "mars",
    4: "avril",
    5: "mai",
    6: "juin",
    7: "juillet",
    8: "août",
    9: "septembre",
    10: "octobre",
    11: "novembre",
    12: "décembre",
}


def ensure_default_css(path: Path) -> None:
    if not path.exists():
        path.write_text(DEFAULT_CSS, encoding="utf-8")


def parse_port(value) -> int:
    try:
        port = int(value)
        if 1 <= port <= 65535:
            return port
    except (TypeError, ValueError):
        pass
    print(f"[Config] Port invalide '{value}', repli sur {DEFAULT_PORT}.")
    return DEFAULT_PORT


def load_or_create_config(path: Path) -> dict:
    if not path.exists():
        path.write_text(
            json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return dict(DEFAULT_CONFIG)

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[Config] Lecture impossible de {path.name} ({exc}), valeurs par défaut utilisées.")
        return dict(DEFAULT_CONFIG)

    cfg = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        if isinstance(raw.get("update_time"), str) and raw["update_time"].strip():
            cfg["update_time"] = raw["update_time"].strip()
        if isinstance(raw.get("download_url"), str) and raw["download_url"].strip():
            cfg["download_url"] = raw["download_url"].strip()
        try:
            timeout_val = float(raw.get("timeout_seconds", DEFAULT_CONFIG["timeout_seconds"]))
            if timeout_val > 0:
                cfg["timeout_seconds"] = timeout_val
        except (TypeError, ValueError):
            pass
        cfg["port"] = parse_port(raw.get("port", DEFAULT_PORT))
    return cfg


def parse_hhmm(value: str) -> time:
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", value.strip())
    if not match:
        print(f"[Config] Format d'heure invalide '{value}', repli sur {DEFAULT_CONFIG['update_time']}.")
        h, m = map(int, DEFAULT_CONFIG["update_time"].split(":"))
        return time(hour=h, minute=m)
    return time(hour=int(match.group(1)), minute=int(match.group(2)))


def parse_iso_dt(date_str: str) -> datetime | None:
    if not date_str:
        return None
    try:
        dt = datetime.fromisoformat(date_str.strip())
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def format_dt_fr(dt: datetime) -> str:
    mois = MOIS_FR.get(dt.month, str(dt.month))
    return f"{dt.day} {mois} {dt.year} à {dt.strftime('%H:%M:%S')}"


def format_date_fr(date_str: str) -> str:
    if not date_str:
        return "Date inconnue"
    try:
        dt = datetime.fromisoformat(date_str.strip())
        return format_dt_fr(dt)
    except ValueError:
        return date_str


def format_date_pdf(date_str: str) -> str:
    if not date_str:
        return "Date inconnue"
    try:
        dt = datetime.fromisoformat(date_str.strip())
        return dt.strftime("%d/%m/%Y à %Hh%M")
    except ValueError:
        return date_str


def format_birth_date(val: dict) -> str:
    jour = str(val.get("Jour") or "").strip()
    mois = str(val.get("Mois") or "").strip()
    annee = str(val.get("Annee") or "").strip()

    if jour.isdigit():
        jour = jour.zfill(2)
    if mois.isdigit():
        mois = mois.zfill(2)

    parts = [p for p in (jour, mois, annee) if p]
    return "/".join(parts)


def format_detail_value(type_champ: str, val: dict) -> str:
    if type_champ == "DATE_DE_NAISSANCE":
        dob = format_birth_date(val)
        commentaire = str(val.get("Commentaire") or "").strip()
        if dob and commentaire:
            return f"{dob} ({commentaire})"
        return dob or commentaire

    parts = []
    for k, v in val.items():
        if v is None or str(v).strip() == "":
            continue
        val_str = str(v).strip()
        if k == "Commentaire":
            parts.append(f"Commentaire : {val_str}")
        else:
            parts.append(f"{k} : {val_str}")
    return " | ".join(parts)


def extract_publication_date(data: dict) -> str:
    if not isinstance(data, dict):
        return ""
    publications = data.get("Publications")
    if not isinstance(publications, dict):
        return ""
    raw = publications.get("DatePublication")
    return str(raw).strip() if raw is not None else ""


def build_state_from_data(data: dict, failed_attempt_str: str | None = None) -> dict:
    publications = data.get("Publications") if isinstance(data, dict) else {}
    if not isinstance(publications, dict):
        publications = {}

    raw_date = str(publications.get("DatePublication") or "").strip()
    parsed_dt = parse_iso_dt(raw_date)
    details = publications.get("PublicationDetail") or []
    if not isinstance(details, list):
        details = []

    items = []
    items_by_id = {}

    for entry in details:
        if not isinstance(entry, dict):
            continue
        id_registre = str(entry.get("IdRegistre", "")).strip()
        nom = (entry.get("Nom") or "").strip()
        nature = str(entry.get("Nature") or "").strip()

        prenoms = []
        aliases = []
        dates_naissance = []
        detail_rows = []

        for detail in entry.get("RegistreDetail") or []:
            if not isinstance(detail, dict):
                continue
            type_champ = str(detail.get("TypeChamp") or "").strip()
            valeurs = detail.get("Valeur") or []
            if not isinstance(valeurs, list):
                continue
            formatted_entries = []

            for val in valeurs:
                if not isinstance(val, dict):
                    continue
                if type_champ == "PRENOM" and val.get("Prenom"):
                    prenoms.append(str(val["Prenom"]).strip())
                elif type_champ == "ALIAS" and val.get("Alias"):
                    aliases.append(str(val["Alias"]).strip())
                elif type_champ == "DATE_DE_NAISSANCE":
                    formatted_dob = format_birth_date(val)
                    if formatted_dob and formatted_dob not in dates_naissance:
                        dates_naissance.append(formatted_dob)

                formatted_val = format_detail_value(type_champ, val)
                if formatted_val:
                    formatted_entries.append(formatted_val)

            if formatted_entries:
                detail_rows.append(
                    {
                        "champ": type_champ or "Champ",
                        "valeur": "\n".join(formatted_entries),
                    }
                )

        record = {
            "id_registre": id_registre,
            "nature": nature,
            "nom": nom,
            "prenoms": prenoms,
            "aliases": aliases,
            "dates_naissance": dates_naissance,
            "detail_rows": detail_rows,
        }
        items.append(record)
        if id_registre:
            items_by_id[id_registre] = record

    return {
        "raw_date": raw_date,
        "parsed_dt": parsed_dt,
        "date_lisible": format_date_fr(raw_date),
        "date_pub_pdf": format_date_pdf(raw_date),
        "items": items,
        "items_by_id": items_by_id,
        "last_failed_attempt": failed_attempt_str,
    }


def load_state_from_file(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return build_state_from_data(data, failed_attempt_str=None)


def download_json_data(url: str, timeout_seconds: float) -> tuple[dict | None, bytes | None]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:162.0) Gecko/20100101 Firefox/162.0",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "fr-FR,en-US;q=0.9,en;q=0.8",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            status = getattr(resp, "status", resp.getcode())
            if status != 200:
                print(f"[MAJ] Réponse HTTP inattendue : {status}")
                return None, None
            payload = resp.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, socket.timeout, OSError) as exc:
        print(f"[MAJ] Échec du téléchargement : {exc}")
        return None, None

    if not payload:
        print("[MAJ] Réponse vide reçue.")
        return None, None

    try:
        text = payload.decode("utf-8")
        data = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"[MAJ] Fichier téléchargé invalide (JSON corrompu) : {exc}")
        return None, None

    if not isinstance(data, dict) or not isinstance(data.get("Publications"), dict):
        print("[MAJ] Structure JSON inattendue (clé 'Publications' absente).")
        return None, None

    return data, payload


def search_items(items: list[dict], query: str) -> list[dict]:
    q = query.strip().casefold()
    if not q:
        return []

    results = []
    for item in items:
        matched_nom = q in item["nom"].casefold()
        matched_prenoms = [p for p in item["prenoms"] if q in p.casefold()]
        matched_aliases = [a for a in item["aliases"] if q in a.casefold()]

        if matched_nom or matched_prenoms or matched_aliases:
            results.append(
                {
                    "id_registre": item["id_registre"],
                    "nature": item["nature"],
                    "nom_match": item["nom"] if matched_nom else "",
                    "prenom_match": ", ".join(matched_prenoms),
                    "alias_match": ", ".join(matched_aliases),
                    "date_naissance": ", ".join(item["dates_naissance"]),
                }
            )
    return results


def sanitize_filename_term(term: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', " ", term).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or "recherche"


def pdf_escape_winansi(text: str) -> bytes:
    raw = text.encode("cp1252", errors="replace")
    out = bytearray()
    for b in raw:
        if b in (0x28, 0x29, 0x5C):
            out.append(0x5C)
        out.append(b)
    return bytes(out)


def build_no_result_pdf(query: str, date_pub_pdf: str, now: datetime) -> tuple[bytes, str]:
    date_dl_str = now.strftime("%d/%m/%Y à %Hh%M")
    file_ts = now.strftime("%Y_%m_%d-%Hh%M")
    safe_term = sanitize_filename_term(query)
    filename = f"Registrenationaldesgels-{safe_term} {file_ts}.pdf"

    lines = [
        ("F1", 10, 72, 730, f"Date de téléchargement: {date_dl_str}"),
        ("F1", 10, 72, 714, f"Date de la publication: {date_pub_pdf}"),
        ("F2", 14, 72, 682, "Registre national des gels"),
        ("F1", 11, 72, 660, f"liste filtrée sur les termes : {query.strip()}"),
        ("F1", 11, 72, 632, "Aucun résultat ne correspond à ce critère de recherche"),
    ]

    stream_parts = [b"BT\n"]
    for font, size, x, y, txt in lines:
        esc = pdf_escape_winansi(txt)
        stream_parts.append(
            f"/{font} {size} Tf 1 0 0 1 {x} {y} Tm (".encode("ascii") + esc + b") Tj\n"
        )
    stream_parts.append(b"ET\n")
    content_stream = b"".join(stream_parts)

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> "
            b"/Contents 6 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        (
            f"<< /Length {len(content_stream)} >>\nstream\n".encode("ascii")
            + content_stream
            + b"endstream"
        ),
        (
            b"<< /Creator (Aspose.Words for .NET 14.1.0.0) "
            b"/Producer (Aspose.Words for .NET 14.1.0.0) >>"
        ),
    ]

    pdf = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]

    for idx, obj_body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{idx} 0 obj\n".encode("ascii"))
        pdf.extend(obj_body)
        pdf.extend(b"\nendobj\n")

    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    pdf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 7 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )

    return bytes(pdf), filename


def render_header_block(date_lisible: str, last_failed_attempt: str | None) -> str:
    esc_date = html.escape(date_lisible)
    failed_line = ""
    if last_failed_attempt:
        failed_line = (
            f'<div class="alert-failed">dernier téléchargement en échec : '
            f"<strong>{html.escape(last_failed_attempt)}</strong></div>"
        )
    return f"""
    <img class="banner" src="/images/bandeau.jpg" alt="Surface gelée avec pièces de monnaie">
    <h1>gel des avoirs</h1>
    {failed_line}
    <div class="meta">Dernière mise à jour : <strong>{esc_date}</strong></div>
    """


def render_search_page(
    date_lisible: str,
    last_failed_attempt: str | None,
    query: str,
    results: list[dict],
    searched: bool,
) -> str:
    esc_query = html.escape(query)
    encoded_q = quote(query)
    header_block = render_header_block(date_lisible, last_failed_attempt)

    rows_html = []
    for r in results:
        esc_id = html.escape(str(r["id_registre"]))
        detail_url = f"/?id={quote(str(r['id_registre']))}&q={encoded_q}"
        rows_html.append(
            "<tr>"
            f'<td><a href="{html.escape(detail_url)}">{esc_id}</a></td>'
            f"<td>{html.escape(str(r['nature']))}</td>"
            f"<td>{html.escape(r['nom_match'] or '—')}</td>"
            f"<td>{html.escape(r['prenom_match'] or '—')}</td>"
            f"<td>{html.escape(r['alias_match'] or '—')}</td>"
            f"<td>{html.escape(r['date_naissance'] or '—')}</td>"
            "</tr>"
        )

    if not searched or not query.strip():
        result_section = "<p>Saisissez un terme dans le formulaire ci-dessus pour lancer une recherche.</p>"
    elif not results:
        pdf_url = f"/pdf?q={encoded_q}"
        result_section = f"""
        <div class="no-result">
            <p>Aucun résultat trouvé pour « <strong>{esc_query}</strong> ».</p>
            <p><a class="btn" href="{html.escape(pdf_url)}">Télécharger l'attestation PDF</a></p>
        </div>
        """
    else:
        result_section = f"""
        <p><strong>{len(results)}</strong> résultat(s) pour « <strong>{esc_query}</strong> » :</p>
        <table>
            <thead>
                <tr>
                    <th>ID</th>
                    <th>Nature</th>
                    <th>Nom</th>
                    <th>Prénom</th>
                    <th>Alias</th>
                    <th>Date de naissance</th>
                </tr>
            </thead>
            <tbody>
                {"".join(rows_html)}
            </tbody>
        </table>
        """

    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="utf-8">
    <title>Gel des avoirs</title>
    <link rel="stylesheet" href="/style.css">
</head>
<body>
    {header_block}

    <form method="get" action="/">
        <input type="text" name="q" value="{esc_query}" placeholder="Rechercher un nom, prénom ou alias..." autofocus>
        <button type="submit">Rechercher</button>
    </form>

    {result_section}
</body>
</html>"""


def render_detail_page(
    date_lisible: str,
    last_failed_attempt: str | None,
    record_id: str,
    record: dict | None,
    back_query: str,
) -> str:
    esc_id = html.escape(record_id)
    back_url = f"/?q={quote(back_query)}" if back_query != "" else "/"
    header_block = render_header_block(date_lisible, last_failed_attempt)

    if record is None:
        detail_body = f"<p>Aucun enregistrement trouvé pour l'identifiant <strong>{esc_id}</strong>.</p>"
    else:
        rows = [
            ("IdRegistre", record["id_registre"] or "—"),
            ("Nature", record["nature"] or "—"),
            ("Nom", record["nom"] or "—"),
            ("Prénom", ", ".join(record["prenoms"]) or "—"),
            ("Alias", "\n".join(record["aliases"]) or "—"),
            ("Date de naissance", ", ".join(record["dates_naissance"]) or "—"),
        ]
        for d in record["detail_rows"]:
            if d["champ"] not in {"PRENOM", "ALIAS", "DATE_DE_NAISSANCE"}:
                rows.append((d["champ"], d["valeur"]))

        rows_html = "".join(
            f"<tr><th>{html.escape(label)}</th><td>{html.escape(val)}</td></tr>"
            for label, val in rows
        )
        detail_body = f"""
        <h2>Détail de l'enregistrement #{esc_id}</h2>
        <table>
            <tbody>
                {rows_html}
            </tbody>
        </table>
        """

    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="utf-8">
    <title>Détail #{esc_id} - Gel des avoirs</title>
    <link rel="stylesheet" href="/style.css">
</head>
<body>
    {header_block}

    <div class="toolbar">
        <a class="btn" href="{html.escape(back_url)}">← Retour aux résultats</a>
    </div>

    {detail_body}
</body>
</html>"""


class SharedState:
    def __init__(self, initial_state: dict):
        self._lock = threading.Lock()
        self._state = initial_state

    def get_snapshot(self) -> dict:
        with self._lock:
            return {
                "raw_date": self._state["raw_date"],
                "parsed_dt": self._state["parsed_dt"],
                "date_lisible": self._state["date_lisible"],
                "date_pub_pdf": self._state["date_pub_pdf"],
                "items": self._state["items"],
                "items_by_id": self._state["items_by_id"],
                "last_failed_attempt": self._state.get("last_failed_attempt"),
            }

    def replace_state(self, new_state: dict) -> None:
        with self._lock:
            self._state = new_state

    def set_failed_attempt(self, attempt_str: str) -> None:
        with self._lock:
            self._state["last_failed_attempt"] = attempt_str

    def clear_failed_attempt(self) -> None:
        with self._lock:
            self._state["last_failed_attempt"] = None


class GelHandler(BaseHTTPRequestHandler):
    shared_state: SharedState = None

    def _send_file(self, file_path: Path, forced_content_type: str | None = None) -> None:
        try:
            resolved_root = BASE_DIR.resolve()
            resolved_target = file_path.resolve()
            resolved_target.relative_to(resolved_root)
        except ValueError:
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b"Forbidden")
            return

        if not resolved_target.is_file():
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")
            return

        content = resolved_target.read_bytes()
        content_type = forced_content_type
        if not content_type:
            guessed, _ = mimetypes.guess_type(resolved_target.name)
            content_type = guessed or "application/octet-stream"

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        snap = self.shared_state.get_snapshot()

        if parsed.path == "/style.css":
            self._send_file(CSS_FILE, forced_content_type="text/css; charset=utf-8")
            return

        if parsed.path.startswith("/images/"):
            rel_img = parsed.path.removeprefix("/images/")
            self._send_file(IMAGES_DIR / rel_img)
            return

        if parsed.path == "/pdf":
            query = params.get("q", [""])[0].strip()
            if not query:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Parametre q manquant")
                return

            pdf_bytes, filename = build_no_result_pdf(
                query=query,
                date_pub_pdf=snap["date_pub_pdf"],
                now=datetime.now(),
            )
            encoded_filename = quote(filename)
            ascii_fallback = (
                filename.encode("ascii", errors="ignore").decode("ascii") or "registre.pdf"
            )

            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded_filename}',
            )
            self.send_header("Content-Length", str(len(pdf_bytes)))
            self.end_headers()
            self.wfile.write(pdf_bytes)
            return

        if parsed.path != "/":
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")
            return

        if "id" in params:
            record_id = params.get("id", [""])[0].strip()
            back_query = params.get("q", [""])[0]
            record = snap["items_by_id"].get(record_id)
            html_content = render_detail_page(
                snap["date_lisible"],
                snap["last_failed_attempt"],
                record_id,
                record,
                back_query,
            )
        else:
            searched = "q" in params
            query = params.get("q", [""])[0]
            results = search_items(snap["items"], query) if searched else []
            html_content = render_search_page(
                snap["date_lisible"],
                snap["last_failed_attempt"],
                query,
                results,
                searched,
            )

        body = html_content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


def perform_update_check(shared_state: SharedState, download_url: str, timeout_seconds: float) -> None:
    attempt_dt = datetime.now().astimezone()
    attempt_str = format_dt_fr(attempt_dt)
    print(f"[MAJ] Vérification de la mise à jour depuis {download_url} ({attempt_str})...")

    data, payload = download_json_data(download_url, timeout_seconds=timeout_seconds)
    if data is None or payload is None:
        shared_state.set_failed_attempt(attempt_str)
        return

    new_raw_date = extract_publication_date(data)
    new_dt = parse_iso_dt(new_raw_date)
    if new_dt is None:
        print(f"[MAJ] DatePublication absente ou illisible ('{new_raw_date}'), mise à jour ignorée.")
        shared_state.set_failed_attempt(attempt_str)
        return

    current_snap = shared_state.get_snapshot()
    current_dt = current_snap["parsed_dt"]

    if current_dt is not None and new_dt <= current_dt:
        print(
            f"[MAJ] Pas de nouvelle publication (actuelle : {current_snap['raw_date']}, "
            f"distante : {new_raw_date})."
        )
        shared_state.clear_failed_attempt()
        return

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    new_state = build_state_from_data(data, failed_attempt_str=None)
    TMP_JSON_FILE.write_bytes(payload)

    if JSON_FILE.exists():
        if OLD_JSON_FILE.exists():
            OLD_JSON_FILE.unlink()
        JSON_FILE.replace(OLD_JSON_FILE)

    TMP_JSON_FILE.replace(JSON_FILE)
    shared_state.replace_state(new_state)
    print(
        f"[MAJ] Nouveau fichier installé dans {JSON_FILE} ({new_raw_date}). "
        f"Ancien fichier archivé sous {OLD_JSON_FILE.name}."
    )


def compute_next_run(now: datetime, target_time: time) -> datetime:
    candidate = datetime.combine(now.date(), target_time, tzinfo=now.tzinfo)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def scheduler_loop(shared_state: SharedState, stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        cfg = load_or_create_config(CONFIG_FILE)
        target_time = parse_hhmm(cfg["update_time"])
        timeout_seconds = float(cfg["timeout_seconds"])
        download_url = str(cfg["download_url"])

        now = datetime.now().astimezone()
        next_run = compute_next_run(now, target_time)
        wait_seconds = max(0.0, (next_run - now).total_seconds())
        print(
            f"[Planificateur] Prochaine vérification prévue le "
            f"{next_run.strftime('%Y-%m-%d à %H:%M:%S')} (timeout : {timeout_seconds}s)."
        )

        if stop_event.wait(timeout=wait_seconds):
            break

        cfg = load_or_create_config(CONFIG_FILE)
        perform_update_check(
            shared_state,
            download_url=str(cfg["download_url"]),
            timeout_seconds=float(cfg["timeout_seconds"]),
        )


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    ensure_default_css(CSS_FILE)

    cfg = load_or_create_config(CONFIG_FILE)
    port = int(cfg["port"])

    initial_state = load_state_from_file(JSON_FILE)
    shared_state = SharedState(initial_state)
    GelHandler.shared_state = shared_state

    stop_event = threading.Event()
    worker = threading.Thread(
        target=scheduler_loop,
        args=(shared_state, stop_event),
        name="daily-updater",
        daemon=True,
    )
    worker.start()

    server = ThreadingHTTPServer((HOST, port), GelHandler)
    print(f"Serveur démarré sur http://{HOST}:{port} (fichier : {JSON_FILE})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt du serveur.")
    finally:
        stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
    