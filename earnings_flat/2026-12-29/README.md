# 好決算・横ばい 2026-12-29（v2）

全5405銘柄中、判定可能 472、横ばい候補 **8**、好決算で上昇 16、下落 11。

米国の直近45暦日以内の提出分。提出当日は保留。10-Qは単独四半期、10-Kは通期。前年同期比で売上+15%以上、営業黒字、営業利益率+3pt以上。
2026-11-30 から 2026-12-29 の分割調整終値で±5%以内。期間中の変動幅や決算直後の値動きは条件外。受注・市場予想・一時利益は未判定。

営業利益率の改善幅順。全候補は candidates.csv、除外理由は all.csv。

|銘柄|提出日|比較|売上前年比|営業利益率|改善幅|20日騰落|
|---|---|---|---:|---:|---:|---:|
|[MU](https://www.sec.gov/Archives/edgar/data/723125/000072312526000044/0000723125-26-000044-index.html)|2026-12-18|四半期|+366.3%|82.9%|+38.0pt|+3.17%|
|[EPSN](https://www.sec.gov/Archives/edgar/data/1726126/000110465926131063/0001104659-26-131063-index.html)|2026-11-23|四半期|+116.4%|24.0%|+17.3pt|-4.10%|
|[SMTC](https://www.sec.gov/Archives/edgar/data/88941/000008894126000048/0000088941-26-000048-index.html)|2026-11-24|四半期|+58.4%|26.3%|+14.6pt|+4.28%|
|[ADI](https://www.sec.gov/Archives/edgar/data/6281/000000628126000089/0000006281-26-000089-index.html)|2026-11-24|通期|+37.7%|38.6%|+12.0pt|+2.21%|
|[CIEN](https://www.sec.gov/Archives/edgar/data/936395/000162828026078523/0001628280-26-078523-index.html)|2026-12-11|通期|+35.6%|14.9%|+10.8pt|-4.13%|
|[RDI](https://www.sec.gov/Archives/edgar/data/716634/000071663426000040/0000716634-26-000040-index.html)|2026-11-16|四半期|+25.1%|9.3%|+10.0pt|-4.95%|
|[ORCL](https://www.sec.gov/Archives/edgar/data/1341439/000119312526497485/0001193125-26-497485-index.html)|2026-12-15|四半期|+37.6%|33.6%|+4.2pt|+4.36%|
|[FSI](https://www.sec.gov/Archives/edgar/data/1069394/000149315226053738/0001493152-26-053738-index.html)|2026-11-23|四半期|+35.3%|6.7%|+3.8pt|-4.73%|

判定内訳（未取得はゼロ補完なし）

- await_next_session 3
- below_threshold 437
- down 11
- flat 8
- missing_comparable_usd 130
- missing_period 60
- no_recent_us_gaap 4464
- no_sec_match 37
- price_history_missing 229
- review_filing 10
- up 16
