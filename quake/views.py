from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from .forms import (
    EarthquakeSearchForm,
    CustomUserCreationForm,
    DEFAULT_MIN_MAGNITUDE,
    DEFAULT_MAX_MAGNITUDE,
)
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import re
import requests
from django.views.generic import TemplateView
from quake.models import History
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger

from . import geo


# 「全国」と、未知の都道府県名が来た場合に使う矩形。
# 個々の都道府県の矩形は手入力せず、geo.search_bbox() が境界ポリゴンから計算する。
JAPAN_BBOX = {'minlat': 20.0, 'maxlat': 46.0, 'minlon': 122.0, 'maxlon': 154.0}

# 1回のリクエストでUSGSから取得する最大件数。
RESULT_LIMIT = 2000

# 日本の地震を日本語で見るアプリなので、時刻は日本時間で扱う。
# USGS APIが返すのはUTCのエポックミリ秒なので、表示・出力時に変換する。
# 以前はUTCのまま「発生時刻」として表示していたため、東北地方太平洋沖地震が
# 14:46ではなく05:46と出ていた（9時間のずれ）。
JST = ZoneInfo('Asia/Tokyo')


def jst_year_window_utc(year):
    """日本時間のその1年に対応する、UTCでの検索範囲 (starttime, endtime)。

    USGSは時刻をUTCで解釈するため、'2020-01-01'〜'2020-12-31' と渡すと
    日本時間の2020年とは9時間ずれる。さらに endtime に日付だけを渡すと
    その日の00:00:00と解釈され、12月31日がまるごと抜け落ちていた。
    """
    start = datetime(year, 1, 1, 0, 0, 0, tzinfo=JST)
    end = datetime(year + 1, 1, 1, 0, 0, 0, tzinfo=JST) - timedelta(seconds=1)
    return (start.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'),
            end.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'))

USGS_QUERY_URL = 'https://earthquake.usgs.gov/fdsnws/event/1/query'
# データ本体を返さず、条件に一致する総件数だけを返すエンドポイント。
# 打ち切りが起きたときだけ呼ぶので、通常の検索では追加リクエストは発生しない。
USGS_COUNT_URL = 'https://earthquake.usgs.gov/fdsnws/event/1/count'


def fetch_event_count(params):
    """条件に一致する地震の総件数。取得できなければ None。

    打ち切り警告に「何件のうち何件を表示しているか」を出すためだけに使う。
    ここが失敗しても検索そのものは成立するので、例外は呼び出し側へ伝えない。
    """
    try:
        response = requests.get(USGS_COUNT_URL, params=params, timeout=10)
        if response.status_code != 200:
            return None
        return response.json().get('count')
    except (requests.exceptions.RequestException, ValueError):
        return None


def fetch_earthquakes(prefecture, year, min_magnitude, max_magnitude):
    """指定した都道府県・年・マグニチュード範囲の地震データをUSGS APIから取得する

    戻り値は (地震データのリスト, APIエラーが発生したか, 打ち切り情報) のタプル。
    「検索条件に合う地震が0件だった」のか「APIへの接続自体に失敗した」のかを
    呼び出し側（テンプレート）で区別できるようにするため、エラー有無を分けて返す。

    都道府県を指定した場合、APIに渡す矩形は境界ポリゴンの外接矩形（＋海域ぶんの
    余白）で、取得後に geo.prefecture_of() で1件ずつ属する県を判定する。

    取得は RESULT_LIMIT 件が上限。上限に達した場合は「マグニチュードの大きい順に
    上限件数ぶん」が残る（orderby='magnitude'）。時刻順だと上限に達したときに
    古い月が丸ごと欠落し、2011年のような年では1〜3月——本震とその余震群——が
    すべて消えていた。ただしマグニチュード順にすると、今度は利用者が指定した
    最小マグニチュードが黙って切り上がる（2011年の例では M3.0 指定に対して
    実際には M4.7 以上しか返らない）ので、打ち切りが起きたことを呼び出し側に
    返して画面に明示する。
    """

    # 検索範囲は日本時間のその1年。年が数値として解釈できない場合は
    # USGSに不正な値を投げずに「取得失敗」として扱う。
    year_int = safe_int(year)
    if year_int is None or not 1900 <= year_int <= 2999:
        return [], True, None
    starttime, endtime = jst_year_window_utc(year_int)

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
        'limit': RESULT_LIMIT,
        'minlatitude': coords['minlat'],
        'maxlatitude': coords['maxlat'],
        'minlongitude': coords['minlon'],
        'maxlongitude': coords['maxlon'],
        # 上限で打ち切られるときに大きい地震が残るようにする。
        # 表示順は取得後に時刻順へ並べ直すので、画面の並びは変わらない。
        'orderby': 'magnitude',
        'starttime': starttime,
        'endtime': endtime,
        'minmagnitude': float(min_magnitude),
        'maxmagnitude': float(max_magnitude),
    }

    api_error = False
    try:
        response = requests.get(USGS_QUERY_URL, params=params, timeout=10)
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
            # USGSはUTCのエポックミリ秒を返すので、日本時間に直して表示する
            occurred_at = datetime.fromtimestamp(props['time'] / 1000, tz=timezone.utc)
            earthquakes.append({
                'place': place,
                'magnitude': props['mag'],
                'time': occurred_at.astimezone(JST).strftime('%Y-%m-%d %H:%M:%S'),
                'longitude': point[0],
                'latitude': point[1],
            })

    # APIからはマグニチュードの大きい順で届くので、表示用に時刻の新しい順へ戻す。
    # 'time' は 'YYYY-MM-DD HH:MM:SS' 形式なので文字列の大小＝時刻の前後になる。
    earthquakes.sort(key=lambda earthquake: earthquake['time'], reverse=True)

    truncation = None
    if data and len(data['features']) >= RESULT_LIMIT:
        # 上限件数ちょうどで一致した可能性もあるので、総件数を問い合わせて
        # 本当に打ち切られたときだけ警告する（偶然ちょうど2000件なら出さない）。
        count_params = {key: value for key, value in params.items()
                        if key not in ('limit', 'orderby')}
        total = fetch_event_count(count_params)
        if total is None or total > RESULT_LIMIT:
            # 返ってきた中で最小のマグニチュードが、実際に適用された下限になる
            magnitudes = [feature['properties']['mag']
                          for feature in data['features']
                          if feature['properties']['mag'] is not None]
            truncation = {
                'total': total,
                # APIから取得した件数（＝上限）と、そこから範囲外を除いて実際に
                # 残った件数は一致しない。両方持たないと注意書きの数字が
                # 「出力件数」と食い違う（取得2000件 → 出力1972件 など）。
                'fetched': len(data['features']),
                'kept': len(earthquakes),
                'effective_min_magnitude': min(magnitudes) if magnitudes else None,
            }

    return earthquakes, api_error, truncation


# ファイル名に使ってよい文字。prefecture はGETパラメータをそのまま受けており
# 検証済みの値とは限らないので、記号類（パス区切り・引用符など）は落とす。
# ピリオドも許可しない。パス区切りを消すだけでは '../../' が '....' として残り、
# 拡張子の区切りとも紛らわしくなるため（都道府県名や年に '.' は現れない）。
_FILENAME_SAFE = re.compile(r'[^\w぀-ヿ一-鿿-]+')


def build_export_basename(prefecture, year, min_magnitude, max_magnitude, truncation):
    """ダウンロードするファイル名（拡張子なし）。

    検索条件を含めないと、条件を変えて出力したファイルが全て同じ名前になり
    区別できなくなる。打ち切りが起きたときはその旨も名前に残す。
    """
    parts = ['earthquake_data',
             _FILENAME_SAFE.sub('', str(prefecture))[:20] or 'all',
             _FILENAME_SAFE.sub('', str(year))[:8],
             'M%s-%s' % (min_magnitude, max_magnitude)]
    if truncation:
        parts.append('上限%d件' % truncation['fetched'])
    return '_'.join(parts)


def build_export_meta(prefecture, year, min_magnitude, max_magnitude,
                      shown_count, truncation):
    """Excelの「検索条件」シートに書き出す内容。

    ファイル単体で見たときに、何の条件で取得したデータなのか、時刻が何時基準か、
    全件なのか打ち切られているのかが分かるようにする。
    """
    rows = [
        ['検索条件', ''],
        ['対象年', '%s年' % year],
        ['都道府県', prefecture],
        ['マグニチュード', '%s 〜 %s' % (min_magnitude, max_magnitude)],
        ['出力件数', '%d件' % shown_count],
        ['', ''],
        ['時刻の基準', '日本時間（JST）'],
        ['データ出典', 'USGS Earthquake Catalog API'],
    ]
    if truncation:
        total = ('約%s件' % f"{truncation['total']:,}"
                 if truncation['total'] else '多数')
        note = ('該当する地震が%sあるため、マグニチュードの大きい順に%s件まで'
                '取得し、そのうち検索範囲内の%s件を出力しています。'
                % (total, f"{truncation['fetched']:,}", f"{truncation['kept']:,}"))
        if truncation['effective_min_magnitude']:
            note += ('実際に含まれるのは M%s 以上です。'
                     % truncation['effective_min_magnitude'])
        note += '対象年や都道府県を絞り込むと全件を出力できます。'
        rows.extend([['', ''], ['※ 全件ではありません', note]])
    return rows


def _csv_comment_safe(text):
    """コメント行からASCIIカンマを取り除く。

    コメント行は引用符で囲めない（'#' で始まらないと読み飛ばしてもらえない）ので、
    カンマが1つでも残っているとExcelがそこで列を分けてしまう。
    「約5,782件」が A列「約5」/ B列「782件…」のように割れていた。
    桁区切りは削り、それ以外のカンマは全角の読点に置き換える。
    """
    text = re.sub(r'(?<=\d),(?=\d)', '', text)  # 桁区切り: 5,782 -> 5782
    return text.replace(',', '、')               # 念のための保険


def build_csv_comment_lines(meta_rows):
    """CSVの先頭に置くコメント行。build_export_meta() と同じ内容を使う。

    '#' で始まる行は pandas の comment='#' などが読み飛ばす慣例に従う。
    ラベルと値の区切りはカンマではなくコロンにする。
    """
    lines = []
    for label, value in meta_rows:
        if not label and not value:
            lines.append('#')
        elif value:
            lines.append('# %s: %s' % (label, value))
        else:
            lines.append('# %s' % label)
    return [_csv_comment_safe(line) for line in lines]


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
    min_magnitude = safe_float(request.GET.get('min_magnitude'),
                               default=DEFAULT_MIN_MAGNITUDE)
    max_magnitude = safe_float(request.GET.get('max_magnitude'),
                               default=DEFAULT_MAX_MAGNITUDE)
    prefecture = request.GET.get('prefecture', '全国')

    # 履歴からの再表示かどうかの判定
    from_history = request.GET.get('from_history', 'false').lower() in ['1', 'true']

    earthquakes, api_error, truncation = fetch_earthquakes(
        prefecture, year, min_magnitude, max_magnitude)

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

    # CSV/Excelダウンロード用。ファイル名・「検索条件」シート・CSVのコメント行は
    # 文字列の組み立てをテストしやすいようサーバ側で作る。
    meta_rows = build_export_meta(
        prefecture, year, min_magnitude, max_magnitude, len(earthquakes), truncation)
    export_data = {
        'basename': build_export_basename(
            prefecture, year, min_magnitude, max_magnitude, truncation),
        'meta_rows': meta_rows,
        'csv_comment_lines': build_csv_comment_lines(meta_rows),
    }

    return render(request, 'quake/earthquake_data.html', {
        'all_earthquakes': earthquakes,  # 地図用に全データを渡す
        'page_obj': page_obj,  # テーブル用にページネーション済みデータ
        'year': year,
        'min_magnitude': min_magnitude,
        'max_magnitude': max_magnitude,
        'prefecture': prefecture,
        'api_error': api_error,  # USGS APIへの接続自体に失敗したか（0件と区別して表示するため）
        'truncation': truncation,  # 取得上限で打ち切られたか（Noneなら全件取得できている）
        # CSV/Excelダウンロード用。ファイル名と「検索条件」シートの中身は
        # 文字列の組み立てをテストしやすいようサーバ側で作る。
        'export': export_data,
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







