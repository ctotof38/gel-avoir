#!/usr/bin/env python

import html
import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

JSON_FILE = Path(__file__).with_name("gel-des-avoirs.json")
HOST = "127.0.0.1"
PORT = 8080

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


def format_date_fr(date_str: str) -> str:
    if not date_str:
        return "Date inconnue"
    try:
        dt = datetime.fromisoformat(date_str)
        mois = MOIS_FR.get(dt.month, str(dt.month))
        return f"{dt.day} {mois} {dt.year} à {dt.strftime('%H:%M:%S')}"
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


def load_registre(path: Path) -> tuple[str, list[dict], dict]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    publications = data.get("Publications", {})
    raw_date = publications.get("DatePublication", "")
    date_lisible = format_date_fr(raw_date)
    details = publications.get("PublicationDetail", [])

    items = []
    items_by_id = {}

    for entry in details:
        id_registre = str(entry.get("IdRegistre", "")).strip()
        nom = (entry.get("Nom") or "").strip()
        nature = str(entry.get("Nature") or "").strip()

        prenoms = []
        aliases = []
        dates_naissance = []
        detail_rows = []

        for detail in entry.get("RegistreDetail") or []:
            type_champ = str(detail.get("TypeChamp") or "").strip()
            valeurs = detail.get("Valeur") or []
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

    return date_lisible, items, items_by_id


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


def page_styles() -> str:
    return """
        body { font-family: system-ui, sans-serif; max-width: 1120px; margin: 2rem auto; padding: 0 1rem; }
        .meta { color: #555; margin-bottom: 1.5rem; }
        form { margin-bottom: 1.5rem; display: flex; gap: 0.5rem; }
        input[type="text"] { flex: 1; padding: 0.5rem; font-size: 1rem; }
        button, .btn { display: inline-block; padding: 0.45rem 0.9rem; font-size: 0.95rem; cursor: pointer; text-decoration: none; border: 1px solid #888; background: #f4f4f4; color: #111; border-radius: 4px; }
        button:hover, .btn:hover { background: #e8e8e8; }
        table { width: 100%; border-collapse: collapse; margin-top: 1rem; }
        th, td { border: 1px solid #ccc; padding: 0.5rem 0.75rem; text-align: left; vertical-align: top; white-space: pre-line; }
        th { background: #f4f4f4; width: 22%; }
        thead th { width: auto; }
        .toolbar { margin-bottom: 1rem; }
    """


def render_search_page(date_lisible: str, query: str, results: list[dict], searched: bool) -> str:
    esc_query = html.escape(query)
    esc_date = html.escape(date_lisible)
    encoded_q = quote(query)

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

    if not searched:
        result_section = "<p>Saisissez un terme dans le formulaire ci-dessus pour lancer une recherche.</p>"
    elif not results:
        result_section = f"<p>Aucun résultat trouvé pour « <strong>{esc_query}</strong> ».</p>"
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
    <style>{page_styles()}</style>
</head>
<body>
    <h1>gel des avoirs</h1>
    <div class="meta">Dernière mise à jour : <strong>{esc_date}</strong></div>

    <form method="get" action="/">
        <input type="text" name="q" value="{esc_query}" placeholder="Rechercher un nom, prénom ou alias..." autofocus>
        <button type="submit">Rechercher</button>
    </form>

    {result_section}
</body>
</html>"""


def render_detail_page(date_lisible: str, record_id: str, record: dict | None, back_query: str) -> str:
    esc_date = html.escape(date_lisible)
    esc_id = html.escape(record_id)
    back_url = f"/?q={quote(back_query)}" if back_query != "" else "/"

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
    <title>Détail #{esc_id} - Gel des avoir</title>
    <style>{page_styles()}</style>
</head>
<body>
    <h1>gel des avoir</h1>
    <div class="meta">Dernière mise à jour : <strong>{esc_date}</strong></div>

    <div class="toolbar">
        <a class="btn" href="{html.escape(back_url)}">← Retour aux résultats</a>
    </div>

    {detail_body}
</body>
</html>"""


class GelHandler(BaseHTTPRequestHandler):
    date_lisible = ""
    items = []
    items_by_id = {}

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path != "/":
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")
            return

        params = parse_qs(parsed.query)

        if "id" in params:
            record_id = params.get("id", [""])[0].strip()
            back_query = params.get("q", [""])[0]
            record = self.items_by_id.get(record_id)
            html_content = render_detail_page(self.date_lisible, record_id, record, back_query)
        else:
            searched = "q" in params
            query = params.get("q", [""])[0]
            results = search_items(self.items, query) if searched else []
            html_content = render_search_page(self.date_lisible, query, results, searched)

        body = html_content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


def main():
    date_lisible, items, items_by_id = load_registre(JSON_FILE)
    GelHandler.date_lisible = date_lisible
    GelHandler.items = items
    GelHandler.items_by_id = items_by_id

    server = ThreadingHTTPServer((HOST, PORT), GelHandler)
    print(f"Serveur démarré sur http://{HOST}:{PORT} (fichier : {JSON_FILE.name})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt du serveur.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()