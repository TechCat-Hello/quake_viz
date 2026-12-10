from django.urls import path
from . import views
from .views import mypage_view

# このurls.pyは quakeapp/urls.py から 'quake/' と '' の両方にincludeされている。
# そのためここに書いたルートは /quake/xxx と /xxx の二重定義になる。
# ログインとパスワードリセットは quakeapp/urls.py 側にまとめてある。
urlpatterns = [
    path('earthquake/', views.earthquake_data_view, name='earthquake_data'),
    path('mypage/', mypage_view, name='mypage'),
    path('search/', views.earthquake_search, name='earthquake_search'),
    path('signup/', views.signup_view, name='signup'),
    path('data/', views.earthquake_data_view, name='earthquake_data'),
    path('history/delete/<int:history_id>/', views.delete_history, name='delete_history'),
]







