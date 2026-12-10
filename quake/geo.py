"""都道府県の境界ポリゴンによる震源地の判定。

従来は都道府県ごとに手入力した緯度経度の矩形（bbox）で絞り込んでいたため、
矩形が隣接県にはみ出したり、県の形に対して小さすぎて取りこぼしたりしていた
（例: 旧「大阪府」の矩形は lat 34.6-34.8 / lon 135.4-135.6 しかなく、
2018年大阪府北部地震の震源 34.82N/135.64E がどの県の矩形にも入らなかった）。

ここでは実際の境界ポリゴンを使って、震源地が属する都道府県を1つに決める:

1. どれかの県の陸地ポリゴンの内側なら、その県。
2. どの県の内側でもない（＝海上）場合、最も近い県が COASTAL_MARGIN_KM 以内なら
   その県の「沖」として扱う。

2 のルールがないと「千葉県東方沖」「宮城県沖」のような海域の地震がすべて
どの県にも属さなくなる。逆に 1 を先に判定することで、単純な距離バッファのように
隣県の内陸部まで吸い込むことがない（距離だけで 50km 広げると、千葉県の判定に
東京都多摩や神奈川県伊勢原の内陸地震が混ざった）。

境界データ: Natural Earth 1:10m Admin 1 - States, Provinces（パブリックドメイン）。
日本の47都道府県を抽出し、座標を小数第4位（約11m）に丸めてある。
元データは奄美群島（喜界島・奄美大島・加計呂麻島・徳之島・沖永良部島・与論島）を
沖縄県として収録しているため、同梱データ生成時に鹿児島県へ移す補正を入れている
（硫黄鳥島・伊平屋島は27N以北だが本当に沖縄県なので移していない）。
"""

import json
import math
from functools import lru_cache
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent / 'data' / 'prefectures.json'

# 海上の震源を「○○県沖」として拾う距離の上限（km）。
# 30km は、千葉県東方沖・宮城県沖といった沿岸の地震を取りこぼさず、
# かつどの県のものとも言えない遠洋の地震までは広げない値として選んだ。
COASTAL_MARGIN_KM = 30.0

# 緯度1度あたりの距離（km）。経度1度は緯度によって縮むので cos で補正する。
_KM_PER_DEG_LAT = 111.0


@lru_cache(maxsize=1)
def load_prefectures():
    """{都道府県名: {'bbox': [minlat, maxlat, minlon, maxlon], 'rings': [...]}}

    プロセス内で1度だけ読み込んでキャッシュする（約240KB / 約12,700頂点）。
    """
    with DATA_PATH.open(encoding='utf-8') as f:
        return json.load(f)


def _point_in_rings(lon, lat, rings):
    """レイキャスティング法。全リングを通した交差回数の偶奇で判定する。

    偶奇ルールなので、穴（湖など）や複数の島（MultiPolygon）も
    リングを区別せずまとめて扱えば正しく判定できる。
    """
    inside = False
    for ring in rings:
        j = len(ring) - 1
        for i in range(len(ring)):
            xi, yi = ring[i]
            xj, yj = ring[j]
            # 水平に伸ばした半直線が辺 (i, j) と交差するか
            if (yi > lat) != (yj > lat):
                if lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                    inside = not inside
            j = i
    return inside


def _distance_to_rings_km(lon, lat, rings):
    """点から境界線までの最短距離（km）。

    緯度経度を、その緯度でのローカルな平面に換算してから
    各辺への垂線の足を求める。日本の緯度・数十kmの範囲では十分な精度。
    """
    km_per_deg_lon = _KM_PER_DEG_LAT * math.cos(math.radians(lat))
    shortest = math.inf
    for ring in rings:
        for i in range(len(ring) - 1):
            ax, ay = ring[i]
            bx, by = ring[i + 1]
            # 点と線分の始点を原点にした相対座標（km）
            px = (lon - ax) * km_per_deg_lon
            py = (lat - ay) * _KM_PER_DEG_LAT
            vx = (bx - ax) * km_per_deg_lon
            vy = (by - ay) * _KM_PER_DEG_LAT
            length_sq = vx * vx + vy * vy
            if length_sq == 0:
                t = 0.0
            else:
                # 線分上に射影し、両端からはみ出さないよう 0..1 に収める
                t = max(0.0, min(1.0, (px * vx + py * vy) / length_sq))
            distance = math.hypot(px - vx * t, py - vy * t)
            if distance < shortest:
                shortest = distance
    return shortest


def _bbox_contains(bbox, lon, lat, margin_km=0.0):
    minlat, maxlat, minlon, maxlon = bbox
    if margin_km:
        dlat = margin_km / _KM_PER_DEG_LAT
        # 高緯度で経度の幅が発散しないよう cos に下限を置く
        dlon = margin_km / (_KM_PER_DEG_LAT * max(0.2, math.cos(math.radians(lat))))
        minlat, maxlat = minlat - dlat, maxlat + dlat
        minlon, maxlon = minlon - dlon, maxlon + dlon
    return minlat <= lat <= maxlat and minlon <= lon <= maxlon


def search_bbox(prefecture, margin_km=COASTAL_MARGIN_KM):
    """USGS APIに渡す矩形 [minlat, maxlat, minlon, maxlon]。

    ポリゴンの外接矩形を margin_km だけ広げたもの。手入力ではなく
    ポリゴンから計算するので、県の形と矩形がずれることがない。
    海上判定ぶんの余白が必要なので margin_km だけ広げる。
    """
    prefectures = load_prefectures()
    if prefecture not in prefectures:
        return None
    minlat, maxlat, minlon, maxlon = prefectures[prefecture]['bbox']
    dlat = margin_km / _KM_PER_DEG_LAT
    mid_lat = (minlat + maxlat) / 2
    dlon = margin_km / (_KM_PER_DEG_LAT * max(0.2, math.cos(math.radians(mid_lat))))
    return [minlat - dlat, maxlat + dlat, minlon - dlon, maxlon + dlon]


def prefecture_of(lon, lat, margin_km=COASTAL_MARGIN_KM):
    """震源地が属する都道府県名。属さなければ None。

    まず陸地ポリゴンの内側かを見て、海上なら最も近い県を返す。
    どの点も最大1県にしか属さないので、県をまたいだ二重計上は起きない。
    """
    prefectures = load_prefectures()

    # 1. 陸上か（bboxで候補を絞ってからポリゴン判定する）
    for name, pref in prefectures.items():
        if _bbox_contains(pref['bbox'], lon, lat):
            if _point_in_rings(lon, lat, pref['rings']):
                return name

    # 2. 海上。margin_km 以内で最も近い県の「沖」とみなす
    nearest, nearest_distance = None, margin_km
    for name, pref in prefectures.items():
        if not _bbox_contains(pref['bbox'], lon, lat, margin_km):
            continue
        distance = _distance_to_rings_km(lon, lat, pref['rings'])
        if distance <= nearest_distance:
            nearest, nearest_distance = name, distance
    return nearest


def is_in_prefecture(lon, lat, prefecture, margin_km=COASTAL_MARGIN_KM):
    """震源地が指定した都道府県に属するか。"""
    return prefecture_of(lon, lat, margin_km) == prefecture
