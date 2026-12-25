#!/usr/bin/env python3
"""Keep the papers section of index.html current from PubMed.

Run by .github/workflows/update-publications.yml on the 1st and the 15th of
each month. It needs nothing but Python's standard library.

What it does
  1. Asks PubMed for every record under SEARCH, the same search the home page
     links to, newest first.
  2. Decides which of those records are Shyam Raghavan's (see below).
  3. Rewrites two things in index.html and nothing else:
       - the number in "N peer-reviewed publications";
       - everything between the newest-papers:start and newest-papers:end
         comments (the "Most recent" list and its "Last checked" line).
  4. Records what it decided in .github/publications.json.

Whose paper is it
  PubMed's author search can return a namesake's paper. A record counts as his
  only if it is listed under "confirmed" in .github/publications.json, or it
  passes this check and is then added there by the script:
       - an author is named exactly Raghavan with the first name Shyam,
         Shyam S or Shyam Sampath; and
       - one of: his affiliation on the record names one of INSTITUTIONS; or
         PubMed gives no usable affiliation for him (none, or a fragment such
         as "Departments of Pathology, and.") and a co-author's names
         CURRENT_INSTITUTION; or at least two co-authors also appear on papers
         already confirmed as his.
  A record that fails goes under "held": it stays off the page and out of the
  count, and the run that first sees it ends as failed so that it gets looked
  at. To settle one, move its number from "held" to "confirmed" (his) or to
  "not_mine" (someone else's) in .github/publications.json.

What is left out
  Preprints and correction notices are never counted or listed, because the
  page says "peer-reviewed publications". A paper the page already links by
  hand is counted but not repeated in the "Most recent" list. A quiz that
  PubMed files as two records, "...: Challenge" and "...: Answer", is counted
  as PubMed counts it (twice) but listed once, as the Challenge.

When a run ends as failed
  GitHub emails the repository's owner about a failed run, so a run fails only
  when someone needs to look:
       - a record was held for the first time (see above);
       - index.html no longer has the two comments or the count sentence;
       - PubMed could not be read and the page was last refreshed two or more
         months ago.
  If PubMed is only busy or down for a day, the run changes nothing, says so
  in a warning and ends as passed; the next run tries again.

Nothing here is specific to GitHub: `python3 update_publications.py --root DIR`
works on any copy of the site that can reach PubMed.
"""

import argparse
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

# ---- settings ---------------------------------------------------------------

SEARCH = "Raghavan Shyam[Author]"          # the search index.html links to
SHOW = 5                                    # papers in the "Most recent" list
LAST_NAME = "Raghavan"
FORE_NAMES = {"shyam", "shyam s", "shyam sampath"}   # as PubMed spells his first name
INSTITUTIONS = [                            # places he has worked or trained
    "University of Colorado",
    "Anschutz",
    "University of Virginia",
    "Stanford",
    "University of California, San Francisco",
    "UCSF",
]
CURRENT_INSTITUTION = ["University of Colorado", "Anschutz"]
# An affiliation with none of these words does not say where someone works.
PLACE_WORDS = re.compile(
    r"universit|hospital|institut|cent(er|re)|college|school|clinic|laborator"
    r"|health|medical|foundation", re.I)
NOT_COUNTED = {                             # PubMed publication types
    "Preprint",
    "Published Erratum",
    "Retraction of Publication",
    "Expression of Concern",
}
TIME_ZONE = "America/Denver"                # for the "Last checked" month

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
TOOL = "site-publication-list"              # how the script names itself to PubMed
START = "newest-papers:start"
END = "newest-papers:end"
COUNT_RE = re.compile(r"\d+(?= peer-reviewed publications)")
DOI_RE = re.compile(r"^10\.\d{4,9}/[^\s\"<>]+$")
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


class Stop(Exception):
    """Something is wrong enough that nothing should be written."""


class Busy(Stop):
    """PubMed did not answer, or answered with less than it should."""


# ---- PubMed -----------------------------------------------------------------

def fetch(endpoint, params):
    """POST to an E-utilities endpoint, with a few patient retries."""
    data = urllib.parse.urlencode(dict(params, tool=TOOL)).encode()
    request = urllib.request.Request(
        EUTILS + endpoint, data=data, headers={"User-Agent": TOOL})
    last = None
    for attempt in range(5):
        if attempt:
            time.sleep(5 * attempt)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except Exception as error:  # network trouble, or PubMed busy
            last = error
            print(f"  {endpoint}: attempt {attempt + 1} failed ({error})")
    raise Busy(f"PubMed did not answer ({endpoint}): {last}")


def search_ids():
    """Every PubMed ID under SEARCH, most recently added first."""
    raw = fetch("esearch.fcgi", {
        "db": "pubmed", "term": SEARCH, "retmode": "json", "retmax": "5000"})
    try:
        result = json.loads(raw)["esearchresult"]
        ids = [i for i in result.get("idlist", []) if i.isdigit()]
        count = int(result.get("count", "0"))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Busy(f"PubMed's search answer could not be read ({error})")
    if count != len(ids) or not ids:
        raise Busy(f"PubMed's search answer looks incomplete "
                   f"(count {count}, {len(ids)} IDs)")
    return ids


def fetch_records(ids):
    """The records for these IDs, parsed. Missing ones are simply absent."""
    records = {}
    for start in range(0, len(ids), 100):
        batch = ids[start:start + 100]
        time.sleep(0.5)
        raw = fetch("efetch.fcgi", {
            "db": "pubmed", "id": ",".join(batch), "retmode": "xml",
            "retmax": str(len(batch))})
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as error:
            raise Busy(f"PubMed's records could not be read ({error})")
        for article in root.iter("PubmedArticle"):
            record = parse_article(article)
            if record:
                records[record["pmid"]] = record
    return records


def text_of(element):
    return "".join(element.itertext()).strip() if element is not None else ""


def title_html(element):
    """The title as safe HTML: italics, subscripts and superscripts kept."""
    keep = {"i": "em", "em": "em", "sub": "sub", "sup": "sup"}

    def walk(node):
        out = html.escape(node.text or "", quote=False)
        for child in node:
            inner = walk(child)
            tag = keep.get(child.tag)
            out += f"<{tag}>{inner}</{tag}>" if tag and inner else inner
            out += html.escape(child.tail or "", quote=False)
        return out

    text = re.sub(r"\s+", " ", walk(element)).strip()
    if text.startswith("[") and text.rstrip(".").endswith("]"):
        text = text.rstrip(".")[1:-1]          # PubMed brackets translated titles
    if text.endswith(".") and not text.endswith("..."):
        text = text[:-1]
    return text


def parse_article(article):
    citation = article.find("MedlineCitation")
    if citation is None:
        return None
    art = citation.find("Article")
    pmid = text_of(citation.find("PMID"))
    if art is None or not pmid.isdigit():
        return None

    authors = []
    for author in art.findall("AuthorList/Author"):
        last = text_of(author.find("LastName"))
        collective = text_of(author.find("CollectiveName"))
        if not last and not collective:
            continue
        authors.append({
            "last": last,
            "fore": text_of(author.find("ForeName")),
            "initials": text_of(author.find("Initials")),
            "collective": collective,
            "affiliations": [text_of(a) for a in
                             author.findall("AffiliationInfo/Affiliation")],
        })

    issue = art.find("Journal/JournalIssue")
    year = ""
    if issue is not None:
        year = text_of(issue.find("PubDate/Year"))
        if not year:
            found = re.search(r"(19|20)\d\d", text_of(issue.find("PubDate/MedlineDate")))
            year = found.group(0) if found else ""
    if not year:
        year = text_of(art.find("ArticleDate/Year"))

    doi = ""
    for node in article.findall("PubmedData/ArticleIdList/ArticleId"):
        if node.get("IdType") == "doi":
            doi = text_of(node)
    if not doi:
        for node in art.findall("ELocationID"):
            if node.get("EIdType") == "doi":
                doi = text_of(node)
    if not DOI_RE.match(doi):
        doi = ""

    pages = text_of(art.find("Pagination/MedlinePgn"))
    if not pages:
        start = text_of(art.find("Pagination/StartPage"))
        end = text_of(art.find("Pagination/EndPage"))
        pages = f"{start}-{end}" if start and end and end != start else start

    title_node = art.find("ArticleTitle")
    return {
        "pmid": pmid,
        "title": title_html(title_node) if title_node is not None else "",
        "plain_title": re.sub(r"\s+", " ", text_of(title_node)),
        "journal": (text_of(art.find("Journal/ISOAbbreviation"))
                    or text_of(art.find("Journal/Title"))),
        "year": year,
        "volume": text_of(issue.find("Volume")) if issue is not None else "",
        "issue": text_of(issue.find("Issue")) if issue is not None else "",
        "pages": pages,
        "doi": doi,
        "types": [text_of(t) for t in art.findall("PublicationTypeList/PublicationType")],
        "status": text_of(article.find("PubmedData/PublicationStatus")),
        "authors": authors,
    }


# ---- whose paper is it --------------------------------------------------------

def is_him(author):
    fore = re.sub(r"[.\s]+", " ", author["fore"]).strip().lower()
    return author["last"] == LAST_NAME and fore in FORE_NAMES


def author_key(author):
    return f"{author['last']} {author['initials']}".strip()


def named_in(texts, places):
    joined = " ".join(texts).lower()
    for place in places:
        if place.lower() in joined:
            return place
    return ""


def check_his(record, known_coauthors):
    """(True, why) if the record passes the check, else (False, why not)."""
    him = [a for a in record["authors"] if is_him(a)]
    if not him:
        return False, "no author is listed under one of his name forms"
    him = him[0]
    others = [a for a in record["authors"] if a is not him]
    place = named_in(him["affiliations"], INSTITUTIONS)
    if place:
        return True, f"his affiliation names {place}"
    if not PLACE_WORDS.search(" ".join(him["affiliations"])):
        for other in others:
            place = named_in(other["affiliations"], CURRENT_INSTITUTION)
            if place:
                return True, (f"PubMed gives no usable affiliation for him "
                              f"and a co-author's names {place}")
    shared = sorted({author_key(a) for a in others if a["last"]} & known_coauthors)
    if len(shared) >= 2:
        return True, (f"{len(shared)} co-authors are on papers already "
                      f"confirmed as his ({', '.join(shared[:3])})")
    where = "; ".join(him["affiliations"])[:160] or "no affiliation given"
    return False, (f"the name matches but nothing else ties it to him "
                   f"({where}; {len(shared)} known co-authors)")


# ---- the words on the page ----------------------------------------------------

def short_name(author):
    if author["collective"]:
        return author["collective"]
    return f"{author['last']} {author['initials']}".strip()


def author_line(authors):
    """Same pattern as the hand-picked list: all six, or three and et al."""
    names = [short_name(a) for a in authors]
    mine = next((i for i, a in enumerate(authors) if is_him(a)), None)
    if len(names) <= 6:
        line = ", ".join(names)
    elif mine is not None and mine < 6:
        line = ", ".join(names[:6]) + ", et al"
    elif mine is None:
        line = ", ".join(names[:3]) + ", et al"
    else:
        line = ", ".join(names[:3]) + ", et al., " + names[mine]
        if mine != len(names) - 1:
            line += ", et al"
    return line + "."


def page_range(pages):
    """1270-6 -> 1270–1276, 669-671 -> 669–671, e189-e190 -> e189–e190."""
    pages = pages.strip().rstrip(".")
    found = re.fullmatch(r"(\d+)-(\d+)", pages)
    if found and len(found.group(2)) < len(found.group(1)):
        first, last = found.groups()
        pages = f"{first}-{first[:len(first) - len(last)]}{last}"
    return pages.replace("-", "–")


def cite_html(record):
    journal = record["journal"]
    if not journal.endswith("."):
        journal += "."
    out = f"{html.escape(author_line(record['authors']), quote=False)} "
    out += f"<em>{html.escape(journal, quote=False)}</em> "
    out += html.escape(record["year"], quote=False)
    if record["volume"]:
        out += ";" + html.escape(record["volume"], quote=False)
        if record["issue"]:
            out += f"({html.escape(record['issue'], quote=False)})"
        if record["pages"]:
            out += ":" + html.escape(page_range(record["pages"]), quote=False)
        out += "."
    elif record["pages"] and record["status"] != "aheadofprint":
        out += ":" + html.escape(page_range(record["pages"]), quote=False) + "."
    else:
        out += ". Online ahead of print."
    return out


def link_of(record):
    if record["doi"]:
        return "https://doi.org/" + urllib.parse.quote(record["doi"], safe="/:;()._-")
    return f"https://pubmed.ncbi.nlm.nih.gov/{record['pmid']}/"


def quiz_key(record):
    """Journal and title stem of a two-part quiz, or None."""
    found = re.match(r"(.+?):\s*(challenge|answer)$",
                     record["plain_title"].rstrip(". "), re.I)
    if not found:
        return None
    return record["journal"], found.group(1).strip().lower(), found.group(2).lower()


def label_of(record):
    title = record["plain_title"].rstrip(".")
    return f"{record['year']} {record['journal']}. {title}"[:200]


def block_html(records, checked):
    pad = " " * 8
    lines = [f"{pad}<h3 class=\"newest-head\">Most recent</h3>",
             f"{pad}<ol class=\"papers papers-newest\">"]
    for record in records:
        lines += [
            f"{pad}  <li>",
            f"{pad}    <a class=\"paper-title\" href=\"{html.escape(link_of(record))}\">"
            f"{record['title']}</a>",
            f"{pad}    <p class=\"cite\">{cite_html(record)}</p>",
            f"{pad}  </li>",
        ]
    lines += [
        f"{pad}</ol>",
        f"{pad}<p class=\"pubmed-note\">From PubMed, updated automatically each month. "
        f"Last checked {checked}.</p>",
    ]
    return "\n".join(lines)


def month_now():
    try:
        from zoneinfo import ZoneInfo
        now = datetime.datetime.now(ZoneInfo(TIME_ZONE))
    except Exception:
        now = datetime.datetime.now(datetime.timezone.utc)
    return f"{MONTHS[now.month - 1]} {now.year}", now.strftime("%Y-%m-%d")


def months_since_check(root):
    """Whole months since the page's "Last checked" month, or None if unknown."""
    try:
        with open(os.path.join(root, "index.html"), encoding="utf-8") as handle:
            found = re.search(r"Last checked ([A-Z][a-z]+) (\d{4})", handle.read())
    except OSError:
        return None
    if not found or found.group(1) not in MONTHS:
        return None
    today = month_now()[1]
    return ((int(today[:4]) - int(found.group(2))) * 12
            + int(today[5:7]) - (MONTHS.index(found.group(1)) + 1))


# ---- the run ------------------------------------------------------------------

def run(root, checked=None, today=None, ids=None, records=None):
    index_path = os.path.join(root, "index.html")
    state_path = os.path.join(root, ".github", "publications.json")
    with open(index_path, encoding="utf-8") as handle:
        page = handle.read()
    with open(state_path, encoding="utf-8") as handle:
        state = json.load(handle)
    for key in ("confirmed", "held", "not_mine", "added_by_check"):
        state.setdefault(key, {})

    start = re.search(r"^[ \t]*<!-- " + START + r"\b[^\n]*-->[ \t]*\n", page, re.M)
    end = re.search(r"^[ \t]*<!-- " + END + r" -->", page, re.M)
    if (not start or not end or end.start() < start.end()
            or page.count(START) != 1 or page.count(END) != 1):
        raise Stop("index.html does not have one newest-papers:start and one "
                   "newest-papers:end comment, in that order")
    if len(COUNT_RE.findall(page)) != 1:
        raise Stop('index.html does not say "N peer-reviewed publications" exactly once')

    if checked is None or today is None:
        checked, today = month_now()
    if ids is None:
        ids = search_ids()
        print(f"PubMed lists {len(ids)} records for {SEARCH}")
    if len(state["confirmed"]) and len(ids) < 0.8 * len(state["confirmed"]):
        raise Busy(f"PubMed returned {len(ids)} records, far fewer than the "
                   f"{len(state['confirmed'])} confirmed last time")
    if records is None:
        records = fetch_records(ids)
    missing = [i for i in ids if i not in records]
    if len(missing) > 0.1 * len(ids):
        raise Busy(f"PubMed sent no record for {len(missing)} of {len(ids)} IDs")

    known = set()
    for pmid in ids:
        if pmid in state["confirmed"] and pmid in records:
            known |= {author_key(a) for a in records[pmid]["authors"]
                      if a["last"] and not is_him(a)}

    new_held = []
    for pmid in ids:
        record = records.get(pmid)
        if not record or pmid in state["confirmed"] or pmid in state["not_mine"]:
            continue
        his, why = check_his(record, known)
        if his:
            state["confirmed"][pmid] = label_of(record)
            state["added_by_check"][pmid] = f"{today}: {why}"
            state["held"].pop(pmid, None)
            print(f"  added {pmid}: {why}. {label_of(record)}")
        else:
            if pmid not in state["held"]:
                new_held.append(pmid)
            state["held"][pmid] = f"{label_of(record)} | held: {why}"
            print(f"  HELD {pmid}: {why}. {label_of(record)}")

    mine = [records[p] for p in ids if p in state["confirmed"] and p in records]
    for record in mine:
        state["confirmed"][record["pmid"]] = label_of(record)
    counted = [r for r in mine if not NOT_COUNTED & set(r["types"])]
    if not counted:
        raise Stop("no confirmed paper is left to count")

    outside = (page[:start.end()] + page[end.start():]).lower()
    challenges = {quiz_key(r)[:2]: r for r in counted
                  if quiz_key(r) and quiz_key(r)[2] == "challenge"}
    quizzes_listed = set()
    shown = []
    for record in counted:
        quiz = quiz_key(record)
        if quiz:
            if quiz[:2] in quizzes_listed:
                continue
            quizzes_listed.add(quiz[:2])
            record = challenges.get(quiz[:2], record)
        on_page = (record["doi"] and f"doi.org/{record['doi'].lower()}\"" in outside) \
            or f"pubmed.ncbi.nlm.nih.gov/{record['pmid']}/\"" in outside
        if on_page or not record["title"] or not record["journal"] or not record["year"]:
            continue
        shown.append(record)
        if len(shown) == SHOW:
            break
    if not shown:
        raise Stop("nothing to show in the Most recent list")

    new_page = page[:start.end()] + block_html(shown, checked) + "\n" + page[end.start():]
    new_page = COUNT_RE.sub(str(len(counted)), new_page)

    for key in ("confirmed", "held", "not_mine", "added_by_check"):
        state[key] = dict(sorted(state[key].items(), key=lambda kv: -int(kv[0])))
    new_state = json.dumps(state, indent=2, ensure_ascii=False) + "\n"

    with open(state_path, encoding="utf-8") as handle:
        old_state = handle.read()
    if new_page != page:
        with open(index_path, "w", encoding="utf-8") as handle:
            handle.write(new_page)
    if new_state != old_state:
        with open(state_path, "w", encoding="utf-8") as handle:
            handle.write(new_state)

    summary = [
        f"PubMed search: {SEARCH} ({len(ids)} records)",
        f"Confirmed as his: {len(mine)}; counted on the page: {len(counted)} "
        f"(left out as preprints or corrections: {len(mine) - len(counted)})",
        f"Held back: {len(state['held'])}" + (f" (new this run: {', '.join(new_held)})"
                                             if new_held else ""),
        "Most recent list:",
    ] + [f"  {r['pmid']}  {label_of(r)}" for r in shown] + [
        f"index.html {'changed' if new_page != page else 'unchanged'}; "
        f"publications.json {'changed' if new_state != old_state else 'unchanged'}",
    ]
    return {"count": len(counted), "new_held": new_held, "summary": summary,
            "changed": new_page != page or new_state != old_state,
            "records": records, "ids": ids, "state": state, "shown": shown}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", default=".", help="folder that holds index.html")
    parser.add_argument("--details", action="store_true",
                        help="also print one line per PubMed record")
    args = parser.parse_args()
    try:
        result = run(args.root)
    except Busy as busy:
        why = " ".join(str(busy).split())
        behind = months_since_check(args.root)
        if behind is None or behind >= 2:
            print(f"::error::PubMed could not be read, and the papers on the home "
                  f"page were last refreshed two or more months ago. Nothing was "
                  f"changed. {why}")
            return 1
        print(f"::warning::PubMed could not be read this time, so nothing was "
              f"changed. The next run tries again. {why}")
        return 0
    except Stop as stop:
        print(f"::error::Stopped, nothing was changed: {' '.join(str(stop).split())}")
        return 1
    print("\n".join(result["summary"]))
    if args.details:
        print("Every record, newest first:")
        for pmid in result["ids"]:
            record = result["records"].get(pmid)
            if not record:
                print(f"  {pmid}  (no record returned)")
                continue
            him = next((a for a in record["authors"] if is_him(a)), None)
            where = ("; ".join(him["affiliations"])[:90] or "-") if him else "NOT LISTED"
            print(f"  {pmid} | {'/'.join(record['types'])} | "
                  f"{him['fore'] if him else '?'} | {where} | {label_of(record)[:110]}")
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as handle:
            handle.write("```\n" + "\n".join(result["summary"]) + "\n```\n")
    output_file = os.environ.get("GITHUB_OUTPUT")
    if output_file:
        with open(output_file, "a", encoding="utf-8") as handle:
            handle.write(f"count={result['count']}\n")
            handle.write(f"new_held={' '.join(result['new_held'])}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
