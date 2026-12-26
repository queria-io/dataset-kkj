{# 入札公告 1 件 1 行。今回取り直した公告日の行は、前回の行を消して今回の行で置き換える。
   ポータルは登録後に公告のキーを振り直すことがある（2023-11 の国土地理院など）ので、
   キーではなく公告日で置き換える。取り直していない公告日の行はそのまま残す。 #}
{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='cft_issue_date') }}

with fetched as (
    select *
    from {{ ref('stg_notices') }}
    {% if is_incremental() %}
    -- 前回のビルドの後に取り直した公告日の行だけを読む
    where retrieved_at > (select max(retrieved_at) from {{ this }})
    {% endif %}
),

-- 同じ公告が隣の日にも出たときに残す行。公告文と添付は 1 件が数十 MB になるので、
-- 行を選ぶ並べ替えには載せず、キーと日付だけで選んでから元の行を読む
picked as (
    select notice_key, file_date
    from fetched
    qualify row_number() over (partition by notice_key order by cft_issue_datetime desc, file_date desc) = 1
)

select * exclude (cft_issue_datetime, file_date)
from fetched
where (notice_key, file_date) in (select (notice_key, file_date) from picked)
    -- 取り直した最初の日より前の公告日は、その日の公告を全部は取っていない。置き換えると残りが消えるので入れない
    and cft_issue_date >= (select min(file_date) from picked)
{% if is_incremental() %}
    -- 公告日が変わって置き換える範囲の外に前の行が残る公告は、前の行を残す（notice_key を重ねない）
    and notice_key not in (
        select notice_key from {{ this }} where cft_issue_date < (select min(file_date) from picked)
    )
{% endif %}
