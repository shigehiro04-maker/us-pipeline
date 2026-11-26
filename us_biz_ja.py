#!/usr/bin/env python3
"""米国株の「事業概要（日本語・1〜2文）」を company_profile.csv の「事業概要」列に入れる（通信なし・数秒）。

  1. fundamentals/biz_ja_manual.tsv にある銘柄（時価総額の大きい約500社。手で書いた要約）はその文
  2. それ以外は、業種（Yahoo の約145業種）・国・従業員数から作る短い説明
     例: 「米国のバイオ医薬品会社（ヘルスケア）。従業員 120人。」
  事業概要を自分で書き換えた銘柄は上書きしない（自動で入れた文と同じときだけ更新する）。

  ~/株分析/.venv/bin/python us_biz_ja.py
"""
import csv
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
F = BASE / "fundamentals"
PROFILE = F / "company_profile.csv"
MANUAL = F / "biz_ja_manual.tsv"
AUTO = F / "biz_ja_auto.json"      # 前回自動で入れた文（手で直した文を上書きしないため）

IND = {
    "Agricultural Inputs": "肥料・農薬メーカー", "Aluminum": "アルミニウムメーカー", "Building Materials": "建設資材メーカー",
    "Chemicals": "化学メーカー", "Coking Coal": "原料炭の採掘会社", "Copper": "銅の鉱山会社", "Gold": "金鉱山会社",
    "Lumber & Wood Production": "木材・製材会社", "Other Industrial Metals & Mining": "金属資源の採掘会社",
    "Other Precious Metals & Mining": "貴金属の採掘会社", "Paper & Paper Products": "製紙会社", "Silver": "銀鉱山会社",
    "Specialty Chemicals": "特殊化学品メーカー", "Steel": "鉄鋼メーカー", "Advertising Agencies": "広告会社",
    "Broadcasting": "放送会社", "Electronic Gaming & Multimedia": "ゲーム会社", "Entertainment": "エンターテインメント会社",
    "Internet Content & Information": "インターネットサービス会社", "Publishing": "出版社", "Telecom Services": "通信会社",
    "Apparel Manufacturing": "衣料品メーカー", "Apparel Retail": "衣料品小売店チェーン", "Auto & Truck Dealerships": "自動車販売店",
    "Auto Manufacturers": "自動車メーカー", "Auto Parts": "自動車部品メーカー", "Department Stores": "百貨店",
    "Footwear & Accessories": "靴・服飾雑貨メーカー", "Furnishings, Fixtures & Appliances": "家具・住宅設備・家電メーカー",
    "Gambling": "カジノ・賭博関連会社", "Home Improvement Retail": "ホームセンター", "Internet Retail": "ネット通販会社",
    "Leisure": "レジャー用品・施設の会社", "Lodging": "ホテル会社", "Luxury Goods": "高級品メーカー",
    "Packaging & Containers": "包装材・容器メーカー", "Personal Services": "個人向けサービス会社",
    "Recreational Vehicles": "レジャー用車両（キャンピングカー・ボート等）メーカー", "Residential Construction": "住宅建設会社",
    "Resorts & Casinos": "リゾート・カジノ運営会社", "Restaurants": "外食チェーン", "Specialty Retail": "専門小売店",
    "Textile Manufacturing": "繊維メーカー", "Travel Services": "旅行サービス会社", "Beverages - Brewers": "ビールメーカー",
    "Beverages - Non-Alcoholic": "清涼飲料メーカー", "Beverages - Wineries & Distilleries": "ワイン・蒸留酒メーカー",
    "Confectioners": "菓子メーカー", "Discount Stores": "ディスカウントストア", "Education & Training Services": "教育サービス会社",
    "Farm Products": "農産物の生産・加工会社", "Food Distribution": "食品卸", "Grocery Stores": "スーパーマーケット",
    "Household & Personal Products": "日用品・化粧品メーカー", "Packaged Foods": "加工食品メーカー", "Tobacco": "たばこ会社",
    "Oil & Gas Drilling": "石油・ガスの掘削会社", "Oil & Gas E&P": "石油・天然ガスの開発生産会社",
    "Oil & Gas Equipment & Services": "油田サービス・機器の会社", "Oil & Gas Integrated": "総合石油会社",
    "Oil & Gas Midstream": "石油・ガスのパイプライン・輸送会社", "Oil & Gas Refining & Marketing": "石油精製・販売会社",
    "Thermal Coal": "一般炭の採掘会社", "Uranium": "ウランの採掘会社", "Asset Management": "資産運用会社",
    "Banks - Diversified": "大手銀行", "Banks - Regional": "地方銀行", "Capital Markets": "証券・投資銀行",
    "Credit Services": "クレジット・消費者金融会社", "Financial Conglomerates": "金融コングロマリット",
    "Financial Data & Stock Exchanges": "取引所・金融データ会社", "Insurance - Diversified": "総合保険会社",
    "Insurance - Life": "生命保険会社", "Insurance - Property & Casualty": "損害保険会社", "Insurance - Reinsurance": "再保険会社",
    "Insurance - Specialty": "専門保険会社", "Insurance Brokers": "保険仲介会社", "Mortgage Finance": "住宅ローン会社",
    "Shell Companies": "特別買収目的会社（SPAC）", "Biotechnology": "バイオ医薬品会社", "Diagnostics & Research": "検査・研究機器の会社",
    "Drug Manufacturers - General": "大手製薬会社", "Drug Manufacturers - Specialty & Generic": "製薬会社（専門薬・後発薬）",
    "Health Information Services": "医療ITサービス会社", "Healthcare Plans": "医療保険会社", "Medical Care Facilities": "病院・医療施設運営会社",
    "Medical Devices": "医療機器メーカー", "Medical Distribution": "医薬品・医療用品卸", "Medical Instruments & Supplies": "医療器具・用品メーカー",
    "Pharmaceutical Retailers": "ドラッグストア", "Aerospace & Defense": "航空宇宙・防衛会社", "Airlines": "航空会社",
    "Airports & Air Services": "空港・航空サービス会社", "Building Products & Equipment": "建材・建築設備メーカー",
    "Business Equipment & Supplies": "事務機器・用品メーカー", "Conglomerates": "複合企業", "Consulting Services": "コンサルティング会社",
    "Electrical Equipment & Parts": "電気機器・部品メーカー", "Engineering & Construction": "建設・エンジニアリング会社",
    "Farm & Heavy Construction Machinery": "農業機械・建設機械メーカー", "Industrial Distribution": "産業用品の卸",
    "Infrastructure Operations": "インフラ運営会社", "Integrated Freight & Logistics": "物流会社", "Marine Shipping": "海運会社",
    "Metal Fabrication": "金属加工会社", "Pollution & Treatment Controls": "環境・水処理装置の会社", "Railroads": "鉄道会社",
    "Rental & Leasing Services": "レンタル・リース会社", "Security & Protection Services": "警備・防犯サービス会社",
    "Specialty Business Services": "企業向けサービス会社", "Specialty Industrial Machinery": "産業機械メーカー",
    "Staffing & Employment Services": "人材サービス会社", "Tools & Accessories": "工具メーカー", "Trucking": "トラック輸送会社",
    "Waste Management": "廃棄物処理会社", "REIT - Diversified": "不動産投資信託（REIT・複合型）",
    "REIT - Healthcare Facilities": "不動産投資信託（REIT・医療施設）", "REIT - Hotel & Motel": "不動産投資信託（REIT・ホテル）",
    "REIT - Industrial": "不動産投資信託（REIT・物流・産業施設）", "REIT - Mortgage": "不動産投資信託（モーゲージREIT）",
    "REIT - Office": "不動産投資信託（REIT・オフィス）", "REIT - Residential": "不動産投資信託（REIT・住宅）",
    "REIT - Retail": "不動産投資信託（REIT・商業施設）", "REIT - Specialty": "不動産投資信託（REIT・特殊施設）",
    "Real Estate - Development": "不動産開発会社", "Real Estate - Diversified": "不動産会社", "Real Estate Services": "不動産サービス会社",
    "Communication Equipment": "通信機器メーカー", "Computer Hardware": "コンピューター機器メーカー", "Consumer Electronics": "家電メーカー",
    "Electronic Components": "電子部品メーカー", "Electronics & Computer Distribution": "電子部品・コンピューター卸",
    "Information Technology Services": "ITサービス会社", "Scientific & Technical Instruments": "計測・科学機器メーカー",
    "Semiconductor Equipment & Materials": "半導体製造装置・材料メーカー", "Semiconductors": "半導体メーカー",
    "Software - Application": "ソフトウェア会社（業務アプリ）", "Software - Infrastructure": "ソフトウェア会社（基盤・セキュリティ）",
    "Solar": "太陽光発電関連会社", "Utilities - Diversified": "電力・ガス会社",
    "Utilities - Independent Power Producers": "発電会社", "Utilities - Regulated Electric": "電力会社",
    "Utilities - Regulated Gas": "ガス会社", "Utilities - Regulated Water": "水道会社", "Utilities - Renewable": "再生可能エネルギー発電会社",
}
COUNTRY = {
    "United States": "米国", "China": "中国", "Canada": "カナダ", "Israel": "イスラエル", "United Kingdom": "英国",
    "Cayman Islands": "ケイマン諸島", "Bermuda": "バミューダ", "Ireland": "アイルランド", "Switzerland": "スイス",
    "Netherlands": "オランダ", "Japan": "日本", "Greece": "ギリシャ", "Singapore": "シンガポール", "Hong Kong": "香港",
    "Taiwan": "台湾", "Brazil": "ブラジル", "Germany": "ドイツ", "France": "フランス", "Australia": "オーストラリア",
    "India": "インド", "Mexico": "メキシコ", "Argentina": "アルゼンチン", "Luxembourg": "ルクセンブルク", "South Korea": "韓国",
    "Sweden": "スウェーデン", "Denmark": "デンマーク", "Monaco": "モナコ", "Chile": "チリ", "Spain": "スペイン", "Italy": "イタリア",
    "Belgium": "ベルギー", "Norway": "ノルウェー", "Finland": "フィンランド", "South Africa": "南アフリカ", "Colombia": "コロンビア",
    "Peru": "ペルー", "Panama": "パナマ", "Uruguay": "ウルグアイ", "Malaysia": "マレーシア", "Indonesia": "インドネシア",
    "Thailand": "タイ", "Philippines": "フィリピン", "Vietnam": "ベトナム", "Turkey": "トルコ", "Cyprus": "キプロス",
    "Jersey": "ジャージー", "Guernsey": "ガーンジー", "British Virgin Islands": "英領バージン諸島", "Bahamas": "バハマ",
    "Puerto Rico": "プエルトリコ", "Austria": "オーストリア", "Kazakhstan": "カザフスタン", "United Arab Emirates": "アラブ首長国連邦",
}
SECTOR = {"Technology": "情報技術", "Healthcare": "ヘルスケア", "Financial Services": "金融", "Industrials": "資本財",
          "Consumer Cyclical": "一般消費財", "Consumer Defensive": "生活必需品", "Energy": "エネルギー", "Basic Materials": "素材",
          "Communication Services": "通信サービス", "Real Estate": "不動産", "Utilities": "公益"}


def rows(p, delim=","):
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=delim))


def emp_text(v):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if n >= 10000:
        return f"従業員 {n / 10000:.1f}万人。".replace(".0万", "万")
    return f"従業員 {n:,}人。"


def template(sec, prof):
    if not (sec.get("industry") or sec.get("sector")):
        return ""                              # 業種が分からない銘柄（決算前のSPACなど）は空欄
    ind = IND.get(sec.get("industry", ""), "")
    if not ind:
        s = SECTOR.get(sec.get("sector", ""), "")
        ind = f"{s}関連の会社" if s else "会社"
    c = prof.get("国") or sec.get("country") or ""
    cj = COUNTRY.get(c, c)
    s = SECTOR.get(sec.get("sector", ""), "")
    return f"{cj + 'の' if cj else ''}{ind}{'（' + s + '）' if s else ''}。{emp_text(prof.get('従業員数'))}"


def main():
    manual = {}
    if MANUAL.exists():
        for line in MANUAL.read_text(encoding="utf-8").splitlines():
            if "\t" in line:
                c, t = line.split("\t", 1)
                manual[c.strip()] = t.strip()
    sec = {r["code"]: r for r in rows(BASE / "tickers" / "us_sectors.csv")}
    auto_prev = json.loads(AUTO.read_text(encoding="utf-8")) if AUTO.exists() else {}
    prof = rows(PROFILE)
    cols = list(prof[0].keys()) if prof else ["コード", "会社URL", "事業概要", "事業概要(英文)", "国", "従業員数", "取得日"]
    auto, n_m, n_t, n_keep = {}, 0, 0, 0
    for r in prof:
        c = r["コード"]
        cur = (r.get("事業概要") or "").strip()
        if cur and cur != auto_prev.get(c):      # 自分で書いた文は残す
            n_keep += 1
            continue
        new = manual.get(c) or template(sec.get(c, {}), r)
        if c in manual:
            n_m += 1
        else:
            n_t += 1
        r["事業概要"] = new
        auto[c] = new
    with open(PROFILE, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(prof)
    AUTO.write_text(json.dumps(auto, ensure_ascii=False), encoding="utf-8")
    print(f"事業概要（日本語）: 要約 {n_m:,}・業種から作成 {n_t:,}・自分で書いたもの {n_keep:,}（維持）")


if __name__ == "__main__":
    main()
