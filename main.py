"""官公需情報ポータルサイト（中小企業庁）の入札公告のデータパイプライン。

1. kkj: 検索 API から公告日ごとに入札公告を取り出す
2. dbt: 取り直した公告日の行を置き換える
"""

import logging

from dbt.cli.main import dbtRunner

from pipelines.kkj import download_kkj
from pipelines.rename_published import rename_published

# dbt を読み込むとルートロガーが先に設定されるので、force で上書きする
logging.basicConfig(level=logging.INFO, format="%(message)s", force=True)
logger = logging.getLogger("pipelines")


def dbt_build():
    dbt = dbtRunner()
    for command in (["deps"], ["build"], ["docs", "generate"]):
        result = dbt.invoke(command)
        if not result.success:
            raise SystemExit(f"dbt {' '.join(command)} failed")


def main():
    # 公開中のバージョンの旧い列名を付け替える。初回の公開の後に消す
    rename_published()

    logger.info("1/2: kkj (入札公告)")
    download_kkj()

    logger.info("2/2: dbt build")
    dbt_build()


if __name__ == "__main__":
    main()
