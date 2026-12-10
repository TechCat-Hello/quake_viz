import re
from pathlib import Path
from unittest.mock import patch, Mock

import requests
from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import get_resolver, reverse

from . import geo
from .forms import (
    EarthquakeSearchForm,
    PREFECTURE_CHOICES,
    DEFAULT_MIN_MAGNITUDE,
    DEFAULT_MAX_MAGNITUDE,
)
from .models import History
from .views import (
    RESULT_LIMIT,
    build_export_basename,
    build_export_meta,
    build_csv_comment_lines,
    safe_float,
    safe_int,
)


def make_usgs_response(features):
    """USGS Earthquake APIのレスポンスを模したMockを作る"""
    response = Mock()
    response.status_code = 200
    response.json.return_value = {'type': 'FeatureCollection', 'features': features}
    return response


def make_feature(place, mag=4.5, time_ms=1_600_000_000_000, lon=139.7, lat=35.7):
    return {
        'geometry': {'coordinates': [lon, lat, 10]},
        'properties': {'place': place, 'mag': mag, 'time': time_ms},
    }


class EarthquakeDataViewTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='tester', password='pass12345')
        self.client.login(username='tester', password='pass12345')

    def test_requires_login(self):
        self.client.logout()
        response = self.client.get('/earthquake/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    @patch('quake.views.requests.get')
    def test_sends_prefecture_bbox_to_usgs(self, mock_get):
        mock_get.return_value = make_usgs_response([])

        self.client.get('/earthquake/', {'prefecture': '東京都'})

        expected = geo.search_bbox('東京都')
        _, kwargs = mock_get.call_args
        params = kwargs['params']
        self.assertEqual(params['minlatitude'], expected[0])
        self.assertEqual(params['maxlatitude'], expected[1])
        self.assertEqual(params['minlongitude'], expected[2])
        self.assertEqual(params['maxlongitude'], expected[3])

    @patch('quake.views.requests.get')
    def test_results_outside_the_prefecture_are_dropped(self, mock_get):
        # APIに渡す矩形はポリゴンの外接矩形なので、矩形には入るが県には属さない
        # 地震が返ってくる。茨城県龍ケ崎あたりの点は千葉県の矩形の中にあり、
        # 利根川をはさんで両県の境界から等距離（11.1km）なので、
        # 距離バッファだけの実装では千葉県に混ざりうる
        mock_get.return_value = make_usgs_response([
            make_feature('Chiba inland', lon=140.12, lat=35.60),
            make_feature('Ryugasaki, Japan', lon=140.06, lat=35.99),
        ])

        response = self.client.get('/earthquake/', {'prefecture': '千葉県'})

        places = [eq['place'] for eq in response.context['all_earthquakes']]
        self.assertIn('Chiba inland', places)
        self.assertNotIn('Ryugasaki, Japan', places)

    @patch('quake.views.requests.get')
    def test_usgs_request_failure_does_not_crash_the_page(self, mock_get):
        # USGSへのリクエストが失敗（タイムアウト等）しても500エラーにならず、
        # 「0件ヒット」ではなく取得失敗である旨がテンプレートに伝わることを確認する
        mock_get.side_effect = requests.exceptions.Timeout('timed out')

        response = self.client.get('/earthquake/', {'prefecture': '東京都'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['all_earthquakes'], [])
        self.assertTrue(response.context['api_error'])
        self.assertContains(response, '地震データの取得に失敗しました')

    @patch('quake.views.requests.get')
    def test_no_matching_results_is_not_reported_as_api_error(self, mock_get):
        # APIは正常に応答したが該当件数が0件のケース。
        # api_error は立てず、「見つかりませんでした」の通常メッセージになることを確認する
        mock_get.return_value = make_usgs_response([])

        response = self.client.get('/earthquake/', {'prefecture': '東京都'})

        self.assertFalse(response.context['api_error'])
        self.assertContains(response, '該当する地震データが見つかりませんでした')

    @patch('quake.views.requests.get')
    def test_zenkoku_excludes_non_japan_results(self, mock_get):
        features = [
            make_feature('10km ESE of Ibaraki, Japan'),
            make_feature('50km SE of Busan, South Korea'),
        ]
        mock_get.return_value = make_usgs_response(features)

        response = self.client.get('/earthquake/', {'prefecture': '全国'})

        places = [eq['place'] for eq in response.context['all_earthquakes']]
        self.assertIn('10km ESE of Ibaraki, Japan', places)
        self.assertNotIn('50km SE of Busan, South Korea', places)

    @patch('quake.views.requests.get')
    def test_specific_prefecture_does_not_filter_by_place_text(self, mock_get):
        # 都道府県を指定した場合の絞り込みは震源の座標で行うため、
        # place文字列に「Japan」が含まれない結果でも除外されないことを確認する
        features = [make_feature('Near Tokyo Bay')]
        mock_get.return_value = make_usgs_response(features)

        response = self.client.get('/earthquake/', {'prefecture': '東京都'})

        places = [eq['place'] for eq in response.context['all_earthquakes']]
        self.assertIn('Near Tokyo Bay', places)

    @patch('quake.views.requests.get')
    def test_search_is_saved_to_history(self, mock_get):
        mock_get.return_value = make_usgs_response([])

        self.client.get('/earthquake/', {
            'year': '2021', 'min_magnitude': '4', 'max_magnitude': '6', 'prefecture': '大阪府',
        })

        self.assertEqual(History.objects.filter(user=self.user).count(), 1)
        history = History.objects.get(user=self.user)
        self.assertEqual(history.start_year, 2021)
        self.assertEqual(history.prefecture, '大阪府')
        self.assertEqual(history.min_magnitude, 4.0)
        self.assertEqual(history.max_magnitude, 6.0)

    @patch('quake.views.requests.get')
    def test_duplicate_search_within_same_minute_not_saved_twice(self, mock_get):
        mock_get.return_value = make_usgs_response([])
        params = {'year': '2021', 'min_magnitude': '4', 'max_magnitude': '6', 'prefecture': '大阪府'}

        self.client.get('/earthquake/', params)
        self.client.get('/earthquake/', params)

        self.assertEqual(History.objects.filter(user=self.user).count(), 1)

    @patch('quake.views.requests.get')
    def test_from_history_replay_does_not_create_history(self, mock_get):
        mock_get.return_value = make_usgs_response([])

        self.client.get('/earthquake/', {
            'year': '2021', 'prefecture': '大阪府', 'from_history': 'true',
        })

        self.assertEqual(History.objects.filter(user=self.user).count(), 0)

    @patch('quake.views.requests.get')
    def test_pagination_page_param_does_not_create_history(self, mock_get):
        mock_get.return_value = make_usgs_response([])

        self.client.get('/earthquake/', {'prefecture': '大阪府', 'page': '2'})

        self.assertEqual(History.objects.filter(user=self.user).count(), 0)


class DeleteHistoryViewTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='owner', password='pass12345')
        self.other_user = User.objects.create_user(username='other', password='pass12345')
        self.history = History.objects.create(
            user=self.other_user, start_year=2020, end_year=2020,
            min_magnitude=3.0, max_magnitude=7.0, prefecture='全国',
        )

    def test_requires_login(self):
        response = self.client.get(f'/history/delete/{self.history.id}/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_cannot_delete_other_users_history(self):
        self.client.login(username='owner', password='pass12345')
        response = self.client.get(f'/history/delete/{self.history.id}/')

        self.assertEqual(response.status_code, 404)
        self.assertTrue(History.objects.filter(id=self.history.id).exists())

    def test_can_delete_own_history(self):
        self.client.login(username='other', password='pass12345')
        response = self.client.get(f'/history/delete/{self.history.id}/')

        self.assertRedirects(response, '/mypage/')
        self.assertFalse(History.objects.filter(id=self.history.id).exists())


class LoginViewTest(TestCase):
    def setUp(self):
        User.objects.create_user(username='tester', password='pass12345')

    def test_login_succeeds_and_redirects_to_mypage(self):
        response = self.client.post(
            '/login/', {'username': 'tester', 'password': 'pass12345'}
        )

        self.assertRedirects(response, '/mypage/')
        self.assertIn('_auth_user_id', self.client.session)

    def test_next_is_honoured_after_login(self):
        response = self.client.post(
            '/login/?next=/search/',
            {'username': 'tester', 'password': 'pass12345', 'next': '/search/'},
        )

        self.assertRedirects(response, '/search/')

    def test_wrong_password_shows_an_error(self):
        response = self.client.post(
            '/login/', {'username': 'tester', 'password': 'wrong-password'}
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].errors)
        self.assertContains(response, 'login-error')
        self.assertNotIn('_auth_user_id', self.client.session)


class PasswordResetUrlTest(TestCase):
    def test_pages_are_served_at_the_root(self):
        for url in ('/password_reset/', '/password_reset/done/', '/reset/done/'):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_reverse_targets_stay_at_the_root(self):
        self.assertEqual(reverse('password_reset'), '/password_reset/')
        self.assertEqual(reverse('password_reset_done'), '/password_reset/done/')
        self.assertEqual(reverse('password_reset_complete'), '/reset/done/')

    def test_reset_email_link_reaches_a_working_page(self):
        User.objects.create_user(
            username='resetter', password='pass12345', email='resetter@example.com'
        )

        response = self.client.post('/password_reset/', {'email': 'resetter@example.com'})

        self.assertRedirects(response, '/password_reset/done/')
        self.assertEqual(len(mail.outbox), 1)
        path = re.search(r'/reset/\S+', mail.outbox[0].body).group(0)
        self.assertFalse(path.startswith('/quake/'))
        self.assertEqual(self.client.get(path, follow=True).status_code, 200)


# quake.urls を 'quake/' と '' の両方にincludeしていた名残で、以前は同じビューが
# /quake/xxx と /xxx の2つのパスから見えていた。名前の重複がゼロである限り、
# 二重includeも1つの名前への複数パス割り当ても起きていない。
class UrlConfTest(TestCase):
    def test_no_url_name_is_registered_more_than_once(self):
        duplicated = {
            name: len(matches)
            for name, matches in get_resolver().reverse_dict.lists()
            if isinstance(name, str) and len(matches) > 1
        }

        self.assertEqual(duplicated, {})

    def test_app_pages_are_served_only_at_the_root(self):
        for url in ('/quake/earthquake/', '/quake/mypage/', '/quake/search/',
                    '/quake/signup/', '/quake/login/', '/quake/password_reset/'):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_earthquake_data_has_a_single_path(self):
        self.assertEqual(reverse('earthquake_data'), '/earthquake/')
        self.assertEqual(self.client.get('/data/').status_code, 404)

    def test_root_redirects_to_the_earthquake_page(self):
        self.assertRedirects(
            self.client.get('/'), '/earthquake/', target_status_code=302
        )


class EarthquakeSearchFormTest(TestCase):
    def test_valid_data(self):
        form = EarthquakeSearchForm(data={
            'year': '2020', 'min_magnitude': '3.0', 'max_magnitude': '7.0', 'prefecture': '東京都',
        })
        self.assertTrue(form.is_valid())

    def test_year_is_required(self):
        form = EarthquakeSearchForm(data={
            'min_magnitude': '3.0', 'max_magnitude': '7.0', 'prefecture': '東京都',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('year', form.errors)

    def test_prefecture_is_optional(self):
        form = EarthquakeSearchForm(data={
            'year': '2020', 'min_magnitude': '3.0', 'max_magnitude': '7.0',
        })
        self.assertTrue(form.is_valid())

    def test_unknown_prefecture_choice_is_rejected(self):
        form = EarthquakeSearchForm(data={
            'year': '2020', 'min_magnitude': '3.0', 'max_magnitude': '7.0', 'prefecture': '架空県',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('prefecture', form.errors)


class SafeConversionHelpersTest(TestCase):
    def test_safe_int_parses_valid_value(self):
        self.assertEqual(safe_int('2020'), 2020)

    def test_safe_int_falls_back_to_default_on_invalid_value(self):
        self.assertEqual(safe_int('not-a-year', default=1900), 1900)
        self.assertEqual(safe_int(None, default=2000), 2000)

    def test_safe_float_parses_valid_value(self):
        self.assertEqual(safe_float('3.5'), 3.5)

    def test_safe_float_falls_back_to_default_on_invalid_value(self):
        self.assertEqual(safe_float('n/a', default=1.0), 1.0)
        self.assertEqual(safe_float(None, default=5.0), 5.0)



class ResultLimitTest(TestCase):
    """取得上限2000件に達したときの挙動（quake/views.py）"""

    def setUp(self):
        self.user = User.objects.create_user(username='tester', password='pass12345')
        self.client.login(username='tester', password='pass12345')

    def _features(self, count, start_mag=9.0):
        # マグニチュード順（大きい順）で届く状況を模す。時刻はあえて逆順にして、
        # 表示時に時刻順へ並べ直されることを確認できるようにする
        return [
            make_feature('eq %d, Japan' % i,
                         mag=round(start_mag - i * 0.001, 3),
                         time_ms=1_600_000_000_000 + i * 86_400_000)
            for i in range(count)
        ]

    @patch('quake.views.requests.get')
    def test_results_are_shown_newest_first_even_though_api_orders_by_magnitude(self, mock_get):
        mock_get.return_value = make_usgs_response(self._features(5))

        response = self.client.get('/earthquake/', {'prefecture': '全国'})

        times = [eq['time'] for eq in response.context['all_earthquakes']]
        self.assertEqual(times, sorted(times, reverse=True))

    @patch('quake.views.requests.get')
    def test_api_is_asked_for_the_largest_events(self, mock_get):
        # 時刻順だと上限に達したとき古い月が丸ごと欠落するため、
        # マグニチュード順で取得して大きい地震を残す
        mock_get.return_value = make_usgs_response([])

        self.client.get('/earthquake/', {'prefecture': '全国'})

        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs['params']['orderby'], 'magnitude')

    @patch('quake.views.requests.get')
    def test_no_warning_when_results_fit_under_the_limit(self, mock_get):
        mock_get.return_value = make_usgs_response(self._features(10))

        response = self.client.get('/earthquake/', {'prefecture': '全国'})

        self.assertIsNone(response.context['truncation'])

    @patch('quake.views.fetch_event_count')
    @patch('quake.views.requests.get')
    def test_no_warning_when_the_total_is_exactly_the_limit(self, mock_get, mock_count):
        # ちょうど上限件数で一致しただけなら打ち切られていないので警告しない
        mock_get.return_value = make_usgs_response(self._features(RESULT_LIMIT))
        mock_count.return_value = RESULT_LIMIT

        response = self.client.get('/earthquake/', {'prefecture': '全国'})

        self.assertIsNone(response.context['truncation'])

    @patch('quake.views.fetch_event_count')
    @patch('quake.views.requests.get')
    def test_warning_reports_the_total_and_the_effective_minimum(self, mock_get, mock_count):
        mock_get.return_value = make_usgs_response(self._features(RESULT_LIMIT))
        mock_count.return_value = 5771

        response = self.client.get('/earthquake/', {'prefecture': '全国'})

        truncation = response.context['truncation']
        self.assertEqual(truncation['total'], 5771)
        self.assertEqual(truncation['fetched'], RESULT_LIMIT)
        # 指定した最小マグニチュードではなく、実際に返ってきた中の最小値を伝える
        self.assertEqual(truncation['effective_min_magnitude'],
                         round(9.0 - (RESULT_LIMIT - 1) * 0.001, 3))
        self.assertContains(response, '表示件数が上限に達しました')

    @patch('quake.views.fetch_event_count')
    @patch('quake.views.requests.get')
    def test_warning_is_still_shown_when_the_count_request_fails(self, mock_get, mock_count):
        # 総件数の問い合わせが失敗しても、打ち切られた事実は伝える
        mock_get.return_value = make_usgs_response(self._features(RESULT_LIMIT))
        mock_count.return_value = None

        response = self.client.get('/earthquake/', {'prefecture': '全国'})

        self.assertIsNotNone(response.context['truncation'])
        self.assertIsNone(response.context['truncation']['total'])
        self.assertContains(response, '表示件数が上限に達しました')

    @patch('quake.views.requests.get')
    def test_count_endpoint_is_not_called_when_under_the_limit(self, mock_get):
        # 通常の検索で余分なリクエストを飛ばさないこと
        mock_get.return_value = make_usgs_response(self._features(10))

        with patch('quake.views.fetch_event_count') as mock_count:
            self.client.get('/earthquake/', {'prefecture': '全国'})

        mock_count.assert_not_called()


class MagnitudeDefaultTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='tester', password='pass12345')
        self.client.login(username='tester', password='pass12345')

    @patch('quake.views.requests.get')
    def test_default_range_includes_earthquakes_above_m7(self, mock_get):
        # 上限7.0が初期値だと、M7超（2011年東北 M9.1、2024年能登 M7.5 など）が
        # スライダーを動かさない限りひとつも表示されなかった
        mock_get.return_value = make_usgs_response([])

        self.client.get('/earthquake/')

        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs['params']['minmagnitude'], DEFAULT_MIN_MAGNITUDE)
        self.assertEqual(kwargs['params']['maxmagnitude'], DEFAULT_MAX_MAGNITUDE)
        self.assertGreater(DEFAULT_MAX_MAGNITUDE, 7.0)

    def test_form_and_view_share_the_same_defaults(self):
        form = EarthquakeSearchForm()
        self.assertEqual(form.fields['min_magnitude'].initial, DEFAULT_MIN_MAGNITUDE)
        self.assertEqual(form.fields['max_magnitude'].initial, DEFAULT_MAX_MAGNITUDE)


class GeoTest(TestCase):
    """境界ポリゴンによる都道府県判定（quake/geo.py）"""

    def test_every_prefecture_choice_has_polygon_data(self):
        # フォームの選択肢とデータのキーがずれると、その県だけ
        # 「全国」の矩形で検索されて静かに壊れるため揃っていることを確認する
        choices = {value for value, _ in PREFECTURE_CHOICES} - {'全国'}
        self.assertEqual(choices, set(geo.load_prefectures()))

    def test_inland_points_resolve_to_their_own_prefecture(self):
        # 各県庁所在地。鹿児島県庁は10m解像度の海岸線では0.3km沖に出るため、
        # 海上判定で拾えること（＝バッファが効いていること）も兼ねて含める
        for name, lon, lat in [
            ('東京都', 139.6917, 35.6895),
            ('大阪府', 135.5203, 34.6863),
            ('北海道', 141.3469, 43.0642),
            ('沖縄県', 127.6809, 26.2124),
            ('鹿児島県', 130.5581, 31.5602),
        ]:
            with self.subTest(name=name):
                self.assertEqual(geo.prefecture_of(lon, lat), name)

    def test_osaka_hokubu_earthquake_is_inside_osaka(self):
        # 2018年大阪府北部地震。旧実装の手入力矩形（lat 34.6-34.8 /
        # lon 135.4-135.6）には入らず、どの県でも拾えなかった震源
        self.assertEqual(geo.prefecture_of(135.64, 34.82), '大阪府')

    def test_offshore_points_belong_to_the_nearest_prefecture(self):
        # 千葉県東方沖。陸地のどの県にも入らないが千葉県として扱う
        self.assertEqual(geo.prefecture_of(140.85, 35.55), '千葉県')

    def test_inland_points_belong_to_their_prefecture_at_any_distance(self):
        # 北海道の内陸（富良野あたり）は道境から107kmあり、海域マージン30kmの
        # はるか外側。陸上判定を省いて距離だけで決める実装にすると、この点は
        # どの県にも属さない扱いになり、内陸の地震が丸ごと結果から消える
        lon, lat = 142.776, 43.401
        self.assertGreater(
            geo._distance_to_rings_km(lon, lat, geo.load_prefectures()['北海道']['rings']),
            geo.COASTAL_MARGIN_KM,
        )
        self.assertEqual(geo.prefecture_of(lon, lat), '北海道')

    def test_far_offshore_points_belong_to_no_prefecture(self):
        # 日本海溝のはるか沖。どの県の「沖」でもない
        self.assertIsNone(geo.prefecture_of(144.5, 38.0))

    def test_search_bbox_covers_the_polygon_plus_the_coastal_margin(self):
        minlat, maxlat, minlon, maxlon = geo.search_bbox('千葉県')
        plat, pmaxlat, plon, pmaxlon = geo.load_prefectures()['千葉県']['bbox']
        self.assertLess(minlat, plat)
        self.assertGreater(maxlat, pmaxlat)
        self.assertLess(minlon, plon)
        self.assertGreater(maxlon, pmaxlon)

    def test_search_bbox_is_none_for_zenkoku(self):
        self.assertIsNone(geo.search_bbox('全国'))
        self.assertIsNone(geo.search_bbox('架空県'))

    def test_amami_islands_belong_to_kagoshima(self):
        # Natural Earth 1:10m は奄美群島（鹿児島県）を沖縄県として収録しているため、
        # 同梱データ生成時にリングを鹿児島県へ移している。データを作り直したときに
        # この補正が抜けても気づきにくいので固定しておく
        for name, lon, lat in [
            ('喜界島', 129.940, 28.320),
            ('奄美大島', 129.494, 28.377),
            ('徳之島', 128.950, 27.780),
            ('沖永良部島', 128.600, 27.400),
            ('与論島', 128.425, 27.044),
        ]:
            with self.subTest(island=name):
                self.assertEqual(geo.prefecture_of(lon, lat), '鹿児島県')

    def test_okinawa_keeps_its_own_northern_islands(self):
        # 奄美の補正で巻き込んではいけない沖縄県の島。
        # 硫黄鳥島は27.86Nで奄美の徳之島より北にあるが久米島町（沖縄県）
        for name, lon, lat in [
            ('硫黄鳥島', 128.237, 27.860),
            ('伊平屋島', 127.974, 27.057),
        ]:
            with self.subTest(island=name):
                self.assertEqual(geo.prefecture_of(lon, lat), '沖縄県')

    def test_no_point_belongs_to_two_prefectures(self):
        # ポリゴンが重なっていると同じ地震が2県で二重計上される
        prefectures = geo.load_prefectures()
        for name, lon, lat in [
            ('東京', 139.6917, 35.6895), ('大阪', 135.5203, 34.6863),
            ('名古屋', 136.9066, 35.1815), ('札幌', 141.3469, 43.0642),
            ('那覇', 127.6809, 26.2124), ('奄美大島', 129.494, 28.377),
        ]:
            with self.subTest(place=name):
                owners = [
                    pref_name for pref_name, pref in prefectures.items()
                    if geo._point_in_rings(lon, lat, pref['rings'])
                ]
                self.assertLessEqual(len(owners), 1, owners)


class JapanTimeTest(TestCase):
    """時刻は日本時間で扱う（quake/views.py）"""

    def setUp(self):
        self.user = User.objects.create_user(username='tester', password='pass12345')
        self.client.login(username='tester', password='pass12345')

    @patch('quake.views.requests.get')
    def test_event_times_are_converted_to_japan_time(self, mock_get):
        # 東北地方太平洋沖地震は日本時間 2011-03-11 14:46:24（UTCでは05:46:24）。
        # UTCのまま表示していたため9時間ずれており、気象庁やニュースの時刻と
        # 突き合わせると必ず食い違っていた
        mock_get.return_value = make_usgs_response([
            make_feature('2011 Great Tohoku Earthquake, Japan',
                         mag=9.1, time_ms=1_299_822_384_000)
        ])

        response = self.client.get('/earthquake/', {'prefecture': '全国', 'year': '2011'})

        times = [eq['time'] for eq in response.context['all_earthquakes']]
        self.assertEqual(times, ['2011-03-11 14:46:24'])

    @patch('quake.views.requests.get')
    def test_search_window_covers_the_japanese_calendar_year(self, mock_get):
        # USGSはUTCで解釈するので、日本時間の1年ぶんにあたるUTCの範囲を渡す。
        # 以前は 'YYYY-01-01'〜'YYYY-12-31' を渡していたため、9時間ずれたうえ
        # endtimeがその日の00:00:00と解釈されて12月31日が丸ごと抜けていた
        mock_get.return_value = make_usgs_response([])

        self.client.get('/earthquake/', {'prefecture': '全国', 'year': '2020'})

        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs['params']['starttime'], '2019-12-31T15:00:00')
        self.assertEqual(kwargs['params']['endtime'], '2020-12-31T14:59:59')

    @patch('quake.views.requests.get')
    def test_invalid_year_is_an_error_and_does_not_call_the_api(self, mock_get):
        response = self.client.get('/earthquake/', {'prefecture': '全国', 'year': 'abc'})

        mock_get.assert_not_called()
        self.assertTrue(response.context['api_error'])
        self.assertEqual(response.context['all_earthquakes'], [])


class ExportMetadataTest(TestCase):
    """ダウンロードファイルの名前と「検索条件」シート（quake/views.py）"""

    def setUp(self):
        self.user = User.objects.create_user(username='tester', password='pass12345')
        self.client.login(username='tester', password='pass12345')

    def test_basename_contains_the_search_conditions(self):
        # 条件を変えて出力したファイルが全て同じ名前になると区別がつかない
        name = build_export_basename('石川県', '2024', 3.0, 10.0, None)
        self.assertEqual(name, 'earthquake_data_石川県_2024_M3.0-10.0')

    def test_basename_marks_a_truncated_export(self):
        name = build_export_basename(
            '全国', '2011', 3.0, 10.0,
            {'total': 5776, 'fetched': 2000, 'kept': 1972, 'effective_min_magnitude': 4.7})
        self.assertTrue(name.endswith('_上限2000件'), name)

    def test_basename_strips_characters_that_are_unsafe_in_a_filename(self):
        # prefecture は choices で検証されないGETパラメータなので、
        # パス区切りや引用符がそのままファイル名に出ないようにする
        name = build_export_basename(
            '../../etc/passwd"x', '2024', 3.0, 10.0, None)
        self.assertNotIn('/', name)
        self.assertNotIn('"', name)
        self.assertNotIn('..', name)

    def test_basename_survives_an_empty_prefecture(self):
        name = build_export_basename('', '2024', 3.0, 10.0, None)
        self.assertEqual(name, 'earthquake_data_all_2024_M3.0-10.0')

    def test_meta_records_the_timezone_and_the_source(self):
        # ファイル単体で見たときに時刻の基準と出典が分かるようにする
        rows = dict(build_export_meta('全国', '2020', 3.0, 10.0, 942, None))
        self.assertEqual(rows['時刻の基準'], '日本時間（JST）')
        self.assertIn('USGS', rows['データ出典'])
        self.assertEqual(rows['出力件数'], '942件')

    def test_meta_has_no_truncation_note_when_everything_was_fetched(self):
        labels = [label for label, _ in build_export_meta(
            '全国', '2020', 3.0, 10.0, 942, None)]
        self.assertNotIn('※ 全件ではありません', labels)

    def test_meta_warns_when_the_export_is_not_complete(self):
        rows = dict(build_export_meta(
            '全国', '2011', 3.0, 10.0, 1972,
            {'total': 5776, 'fetched': 2000, 'kept': 1972, 'effective_min_magnitude': 4.7}))
        note = rows['※ 全件ではありません']
        self.assertIn('約5,776件', note)
        self.assertIn('2,000件', note)
        self.assertIn('M4.7 以上', note)
        # 注意書きが伝える件数は「出力件数」と一致していなければならない。
        # 取得した2000件には範囲外（海外など）が混ざるので、そのまま書くと
        # 「出力件数 1,972件」と「2,000件が含まれています」が矛盾する。
        self.assertIn('1,972件', note)
        self.assertEqual(rows['出力件数'], '1972件')

    @patch('quake.views.requests.get')
    def test_page_passes_the_export_data_to_the_template(self, mock_get):
        mock_get.return_value = make_usgs_response([])

        response = self.client.get('/earthquake/',
                                   {'prefecture': '石川県', 'year': '2024'})

        export = response.context['export']
        self.assertIn('石川県', export['basename'])
        self.assertIn('2024', export['basename'])
        self.assertTrue(export['meta_rows'])
        self.assertContains(response, 'export-data')

    def test_csv_comment_lines_all_start_with_a_hash(self):
        # 1行でも '#' を落とすと、その行がデータとして読まれてCSVが壊れる
        rows = build_export_meta(
            '全国', '2011', 3.0, 10.0, 1972,
            {'total': 5782, 'fetched': 2000, 'kept': 1972, 'effective_min_magnitude': 4.7})
        lines = build_csv_comment_lines(rows)
        self.assertTrue(lines)
        for line in lines:
            with self.subTest(line=line):
                self.assertTrue(line.startswith('#'), line)

    def test_csv_comment_lines_contain_no_ascii_comma(self):
        # コメント行は引用符で囲めない（'#' で始まらないと読み飛ばされない）ため、
        # カンマが1つでも残るとExcelがそこで列を分ける。
        # 「約5,782件」が A列「約5」/ B列「782件…」に割れていた
        rows = build_export_meta(
            'a,b', '2011', 3.0, 10.0, 1972,
            {'total': 5782, 'fetched': 2000, 'kept': 1972, 'effective_min_magnitude': 4.7})
        for line in build_csv_comment_lines(rows):
            with self.subTest(line=line):
                self.assertNotIn(',', line)

    def test_csv_comment_lines_carry_the_truncation_note(self):
        rows = build_export_meta(
            '全国', '2011', 3.0, 10.0, 1972,
            {'total': 5782, 'fetched': 2000, 'kept': 1972, 'effective_min_magnitude': 4.7})
        text = '\n'.join(build_csv_comment_lines(rows))
        self.assertIn('# ※ 全件ではありません: ', text)
        self.assertIn('約5782件', text)
        self.assertIn('日本時間（JST）', text)

    def test_csv_comment_lines_have_no_note_when_everything_was_fetched(self):
        rows = build_export_meta('全国', '2020', 3.0, 10.0, 942, None)
        text = '\n'.join(build_csv_comment_lines(rows))
        self.assertNotIn('全件ではありません', text)
        self.assertIn('# 対象年: 2020年', text)


class TemplateCommentTest(TestCase):
    def test_no_template_comment_spans_multiple_lines(self):
        # Djangoの {# #} は1行コメント専用で、複数行に書くとコメントにならず
        # そのままページに出力される。ソースを読んでも正しく見えるうえ、
        # レンダリングするまで気づけないので全テンプレートを走査して防ぐ。
        # 複数行書きたい場合は {% comment %}〜{% endcomment %} を使う。
        offenders = []
        for path in Path(settings.BASE_DIR).rglob('*.html'):
            for number, line in enumerate(
                    path.read_text(encoding='utf-8').splitlines(), start=1):
                if '{#' in line and '#}' not in line.split('{#', 1)[1]:
                    offenders.append('%s:%d  %s' % (path.name, number, line.strip()))
        self.assertEqual(offenders, [])
