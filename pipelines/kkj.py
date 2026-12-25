"""官公需情報ポータルサイト（中小企業庁）の検索 API から入札公告を取り出す。

API は検索語（Query）・件名・機関名・都道府県のどれかが必須で、全件を返す呼び方が無い。
Query に「NOT 存在しない語」を指定すると、ほかの条件に合う全件が返る。これを公告日
（CFT_Issue_Date）1 日ずつに絞って取る。1 回で返るのは 1,000 件までなので、1 日で
1,000 件を超えたら Query を「q AND 語」と「q ANDNOT 語」に分けて取り直す。2 つは
重ならず、合わせると元の件数になる。

取得の単位は公告日。shared.ingest が、公告日ごとに kkj._source.notices の行を入れ替える。
公告は公開から 1 日ほどたって登録され、公告日より後に登録されるもの（予告）もある。
REFETCH_DAYS 日前から AHEAD_DAYS 日先までの公告日は毎回取り直し、それより前の公告日は 1 度だけ取る。
MAX_MINUTES 分を超えたら残りの公告日を次の回に回す。KKJ_REFRESH=1 を指定すると、すべての公告日を
取り直す（過去の公告日の行を置き換えたいとき）。

出力: kkj._source.notices（1 行 = 1 公告、API の項目のまま。_unit 列は取得した公告日）

データソース: 官公需情報ポータルサイト（中小企業庁） https://www.kkj.go.jp/s/
"""

import logging
import os
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlencode

from shared.fetch import fetch
from shared.ingest import Result, ingest, periods, write_rows

logger = logging.getLogger("pipelines")

API = "https://www.kkj.go.jp/api/"
USER_AGENT = "dataset-kkj (+https://github.com/queria-io/dataset-kkj)"
TABLE = "kkj._source.notices"
# 2021-01-07 に 1 件あり、2021-04 から毎日入っている（2026-11-10 確認）
FIRST_DAY = date(2021, 1, 1)
REFETCH_DAYS = 30
AHEAD_DAYS = 90
# Sync の timeout_minutes (120) から dbt build と fdl commit・push の時間を引いた残り
MAX_MINUTES = int(os.environ.get("KKJ_MAX_MINUTES", "80"))
REFRESH = os.environ.get("KKJ_REFRESH") == "1"
PAGE_LIMIT = 1000
# 利用規約は特定のサーバーからの継続した大量アクセスを禁じている。1 回ずつ間を空ける
INTERVAL_SECONDS = 2.0
EVERYTHING = "NOT zzqqxxnone"
# 1 日の件数が 1,000 を超えたときに Query を分ける語。前から順に使う
SPLIT_TERMS = ["工事", "業務", "委託", "購入", "賃貸借", "保守", "令和", "一般競争入札"]


def decode(body: bytes) -> str:
    """API の本文。BMP の外の文字がサロゲートペアの 3 バイトずつ (CESU-8) で届くことがあるので、組み直す"""
    text = body.decode("utf-8", "surrogatepass")
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def search(query: str, day: date) -> ET.Element:
    time.sleep(INTERVAL_SECONDS)
    params = {"Query": query, "CFT_Issue_Date": day.isoformat(), "Count": PAGE_LIMIT}
    root = ET.fromstring(decode(fetch(f"{API}?{urlencode(params)}", user_agent=USER_AGENT, timeout=180)))
    if (error := root.findtext("Error")) is not None:
        raise RuntimeError(f"{day} {query}: {error}")
    return root


def to_row(result: ET.Element) -> dict:
    """SearchResult 1 件。添付は [{name, uri}]、ほかのタグは文字のまま。"""
    row = {child.tag: child.text for child in result if child.tag not in ("ResultId", "Attachments")}
    row["Attachments"] = [
        {"name": a.findtext("Name"), "uri": a.findtext("Uri")} for a in result.iterfind("Attachments/Attachment")
    ]
    return row


def day_rows(day: date, query: str = EVERYTHING, terms: tuple[str, ...] = tuple(SPLIT_TERMS)) -> Iterator[dict]:
    root = search(query, day)
    hits = int(root.findtext("SearchResults/SearchHits"))
    results = root.findall("SearchResults/SearchResult")
    if hits <= len(results) or not terms:
        if hits > len(results):
            logger.warning("  %s: %d 件中 %d 件しか取れない（分ける語が尽きた）: %s", day, hits, len(results), query)
        yield from map(to_row, results)
        return
    term, rest = terms[0], terms[1:]
    yield from day_rows(day, f"({query}) AND {term}", rest)
    yield from day_rows(day, f"({query}) ANDNOT {term}", rest)


TEXT = (
    "Key ExternalDocumentURI ProjectName Date FileType FileSize LgCode PrefectureName CityCode CityName "
    "Certification OrganizationName CftIssueDate PeriodEndTime Category ProcedureType Location "
    "TenderSubmissionDeadline OpeningTendersEvent ItemCode ProjectDescription retrieved_at"
).split()


def schema():
    import pyarrow as pa

    attachments = pa.list_(pa.struct([("name", pa.string()), ("uri", pa.string())]))
    return pa.schema([*((name, pa.string()) for name in TEXT), ("Attachments", attachments)])


def fetch_day(day: str, out: Path) -> None:
    retrieved_at = datetime.now(UTC).isoformat()
    rows = {row["Key"]: row for row in day_rows(date.fromisoformat(day))}
    write_rows(({**row, "retrieved_at": retrieved_at} for row in rows.values()), out, schema())


def download_kkj() -> Result:
    # PR のビルド確認（FDL_WORKING が無い）は、公告のある直近の 1 日だけを取る
    ahead = AHEAD_DAYS if os.environ.get("FDL_WORKING") else 0
    units = periods(FIRST_DAY, "day", refetch_days=REFETCH_DAYS, ahead_days=ahead)
    # 毎回取り直す公告日を先に取る。過去分の取得が残っていても、直近の公告を毎日更新するため
    recent_first = dict(sorted(units.items(), key=lambda unit: unit[1] is not None))
    return ingest(TABLE, recent_first, fetch_day, refresh=REFRESH, max_minutes=MAX_MINUTES)
