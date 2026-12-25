{# 検索 API から取った入札公告 (kkj._source.notices) を、取得したままの形で読む。
   同じ公告が隣の日にも出ることがある。_unit はどの公告日を指定して取ったかに使う #}

select *
from {{ source('source', 'notices') }}
