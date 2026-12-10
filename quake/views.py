from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from .forms import EarthquakeSearchForm, CustomUserCreationForm 
from datetime import datetime, timedelta, timezone
import requests
from django.views.generic import TemplateView
from quake.models import History
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger

from . import geo


# 「全国」と、未知の都道府県名が来た場合に使う矩形。
# 個々の都道府県の矩形は手入力せず、geo.search_bbox() が境界ポリゴンから計算する。
JAPAN_BBOX = {'minlat': 20.0, 'maxlat': 46.0, 'minlon': 122.0, 'maxlon': 154.0}


def fetch_earthquakes(prefecture, year, min_magnitude, max_magnitude):
    """指定した都道府県・年・マグニチュード範囲の地震データをUSGS APIから取得する

    戻り値は (地震データのリスト, APIエラーが発生したか) のタプル。
    「検索条件に合う地震が0件だった」のか「APIへの接続自体に失敗した」のかを
    呼び出し側（テンプレート）で区別できるようにするため、エラー有無を分けて返す。

    都道府県を指定した場合、APIに渡す矩形は境界ポリゴンの外接矩形（＋海域ぶんの
    余白）で、取得後に geo.prefecture_of() で1件ずつ属する県を判定する。
    """
    url = 'https://earthquake.usgs.gov/fdsnws/event/1/query'

    # 都道府県の矩形は境界ポリゴンから計算する（手入力の座標表は持たない）
    bbox = geo.search_bbox(prefecture)
    if bbox is None:
        # 「全国」および未知の値
        coords = JAPAN_BBOX
    else:
        coords = {'minlat': bbox[0], 'maxlat': bbox[1],
                  'minlon': bbox[2], 'maxlon': bbox[3]}

    params = {
        'format': 'geojson',
        'limit': 2000,
        'minlatitude': coords['minlat'],
        'maxlatitude': coords['maxlat'],
        'minlongitude': coords['minlon'],
        'maxlongitude': coords['maxlon'],
        'orderby': 'time',
        'starttime': f'{year}-01-01',
        'endtime': f'{year}-12-31',
        'minmagnitude': float(min_magnitude),
        'maxmagnitude': float(max_magnitude),
    }

    api_error = False
    try:
        response = requests.get(url, params=params, timeout=10)
        if response.status_code == 200:
            data = response.json()
        else:
            data = None
            api_error = True
    except requests.exceptions.RequestException:
        # ネットワークエラー・タイムアウト時は空の結果として扱う
        # （以前はここで data が代入されず、直後の `if data:` で
        #   UnboundLocalError が発生し500エラーになっていた）
        data = None
        api_error = True

    earthquakes = []
    if data:
        for feature in data['features']:
            point = feature['geometry']['coordinates']
            props = feature['properties']
            place = props['place'].replace("?", "o")
            # APIに渡した矩形はポリゴンの外接矩形なので、矩形には入るが県には
            # 属さない地震（隣県の内陸、遠洋）が混ざる。ここで境界ポリゴンにより
            # 1件ずつ判定して除外する。
            if bbox is not None:
                if not geo.is_in_prefecture(point[0], point[1], prefecture):
                    continue
            # 「全国」選択時は、巨大なbboxに混ざる海外（韓国・台湾・ロシア沿岸など）の
            # 地震を除外するため 'Japan' を含むものだけに絞る。
            elif 'Japan' not in place:
                continue
            earthquakes.append({
                'place': place,
                'magnitude': props['mag'],
                'time': datetime.fromtimestamp(props['time'] / 1000, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
                'longitude': point[0],
                'latitude': point[1],
            })
    return earthquakes, api_error


def save_search_history(user, year_int, min_magnitude, max_magnitude, prefecture):
    """検索条件をHistoryモデルに保存する（直近1分以内の同一条件は重複保存しない）"""
    now = datetime.now(timezone.utc)

    # 重複履歴があるか確認（直近1分以内に同一条件の検索がないか）
    # ※ 以前は searched_at__date/__hour/__minute で比較していたが、
    #   settings.TIME_ZONE='Asia/Tokyo' の下ではDB側の日時比較がJSTに
    #   変換される一方、ここで使うnowはUTCのままだったため、時刻がずれて
    #   重複判定が機能していなかった（常に新規保存されてしまう）。
    #   タイムゾーン変換の影響を受けない時間幅指定に変更して修正。
    exists = History.objects.filter(
        user=user,
        start_year=year_int,
        end_year=year_int,
        min_magnitude=min_magnitude,
        max_magnitude=max_magnitude,
        prefecture=prefecture,
        searched_at__gte=now - timedelta(minutes=1),
    ).exists()

    if not exists:
        History.objects.create(
            user=user,
            start_year=year_int,
            end_year=year_int,
            min_magnitude=min_magnitude,
            max_magnitude=max_magnitude,
            prefecture=prefecture,
            searched_at=now,
        )


# USGS APIから地震データを取得して地図に表示
@login_required
def earthquake_data_view(request):
    # GETリクエストからパラメータ取得
    year = request.GET.get('year', default=2000)
    min_magnitude = safe_float(request.GET.get('min_magnitude'), default=3)
    max_magnitude = safe_float(request.GET.get('max_magnitude'), default=7)
    prefecture = request.GET.get('prefecture', '全国')

    # 履歴からの再表示かどうかの判定
    from_history = request.GET.get('from_history', 'false').lower() in ['1', 'true']

    earthquakes, api_error = fetch_earthquakes(prefecture, year, min_magnitude, max_magnitude)

    # --- 履歴をHistoryモデルに保存 ---
    user_searched = (
        'year' in request.GET or
        'min_magnitude' in request.GET or
        'max_magnitude' in request.GET or
        'prefecture' in request.GET
    )
    if request.user.is_authenticated and not from_history and 'page' not in request.GET and user_searched:
        year_int = safe_int(request.GET.get('year'), default=2000)
        save_search_history(request.user, year_int, min_magnitude, max_magnitude, prefecture)

    # --- ページネーション処理 ---
    page = request.GET.get('page', 1)
    paginator = Paginator(earthquakes, 10)  # 1ページ10件
    try:
        page_obj = paginator.page(page)
    except PageNotAnInteger:
        page_obj = paginator.page(1)
    except EmptyPage:
        page_obj = paginator.page(paginator.num_pages)

    return render(request, 'quake/earthquake_data.html', {
        'all_earthquakes': earthquakes,  # 地図用に全データを渡す
        'page_obj': page_obj,  # テーブル用にページネーション済みデータ
        'year': year,
        'min_magnitude': min_magnitude,
        'max_magnitude': max_magnitude,
        'prefecture': prefecture,
        'api_error': api_error,  # USGS APIへの接続自体に失敗したか（0件と区別して表示するため）
    })

# マイページ
@login_required
def mypage_view(request):
    histories = History.objects.filter(user=request.user).order_by('-searched_at')
    return render(request, 'mypage.html', {'histories': histories})

YEAR_CHOICES = [(str(y), str(y)) for y in range(1900, 2101)]

# 検索ページ：検索フォームを表示（実際の検索・履歴保存はearthquake_dataビューが担当）
@login_required
def earthquake_search(request):
    form = EarthquakeSearchForm(request.GET or None)
    form.fields['year'].choices = YEAR_CHOICES

    return render(request, 'quake/earthquake_search.html', {
        'form': form,
    })

def safe_int(val, default=None):
    try:
        return int(val)
    except (ValueError, TypeError):
        return default
    
def safe_float(val, default=None):
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


# 新規登録ページ
def signup_view(request):
    message = "このアプリでは新規登録はできません"
    return render(request, 'signup.html', {'message': message})

    #新規登録を無効化
    # if request.method == 'POST':
    #     form = CustomUserCreationForm(request.POST)
    #     if form.is_valid():
    #         form.save()
    #         return redirect('login')
    # else:
    #     form = CustomUserCreationForm()
    # return render(request, 'signup.html', {'form': form})

    
@login_required
def delete_history(request, history_id):
    history = get_object_or_404(History, id=history_id, user=request.user)
    history.delete()
    return redirect('mypage')  







