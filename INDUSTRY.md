# 業種分類（SEC SIC v1）

日次の株価・52週高値・押し目条件、ETFの11セクター順位、手動テーマ分類、好決算横ばい v2 の判定は変更しない。既存の `sector` 列は手動テーマ分類として維持する。

## データの出所と時点

- 当該米国セッション日の Massive 一覧に含まれる CIK と、[SEC Financial Statement Data Sets](https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets) の SUB データの CIK を照合する。
- 終了済みの直近5暦四半期を使用し、セッション日より前の最新提出日に記録された SIC を採用。同じ提出日に異なる SIC がある場合、または対応する CIK/提出が無い場合は未分類。最近のIPO・外国企業・分類変更などは未取得・遅延となり得る。四半期公開のためリアルタイムではない。
- `sic_titles.csv` は [SEC公式SIC一覧](https://www.sec.gov/search-filings/standard-industrial-classification-sic-code-list) のコードと英語業種名（444件、2027-01-01取得）。SICはFinvizの業種体系やGICSと異なる。
- 公開SECデータのうち CIK・提出日・SIC だけを `reports/_industry_cache/` に四半期ごとに保存し再利用。取得失敗時は利用できるキャッシュで判定し、無い銘柄は未分類。アクセス拒否・制限を回避しない。
- SECの一括取得に非公式Finvizスクレイピングや追加有料APIを使わない。既存のMassiveキーを利用する。
- 既に完成している過去レポートは再生成しない。新規・欠損日のレポートから追加。後日取得できた分類を過去の完成済みシグナルに無断で適用しない。

## 追加出力

- 日次の `all_stocks.csv`、`signals.csv`、`pullbacks.csv`、好横の `all.csv` / `candidates.csv` に、`sic_code` / `industry` / `industry_source` / `industry_filed` / `industry_cik` を追加。
- `reports/YYYY-MM-DD/industry_summary.csv`: 業種別観測銘柄数・日次騰落率中央値・2%以上上昇数・52週高値数・押し目判定可能数・候補数・候補率。未分類も別行に残す。
- `industry_top10.csv`: 5銘柄以上観測された分類済み業種を騰落率中央値で順位付け。（5銘柄は少数業種の極端値を抑えるための暫定表示基準。投資判断条件ではない。）
- `run.json` の `industry`: 分類済み数・未分類数・分類率・取得済み/未取得四半期。旧 `sector_classified` は手動テーマ分類のまま。
- 好横の `industry_summary.csv`: 業種別の観測数・判定可能数・好決算横ばい/上昇/下落の件数。未分類も表示。

業種別の抽出後リターン検証には、各時点に記録された分類を使う。ここで集計するのは同日観測・候補率であり、期待値を算定したものではない。

## テスト

`python -m unittest -v` と `python check_earnings_flat.py` でオフライン検証。
