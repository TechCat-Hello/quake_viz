from django.urls import path
from . import views
from .views import mypage_view

# アプリ本体のルートのみ。ログインとパスワードリセットは quakeapp/urls.py 側。
# 1つの名前に複数のパスを割り当てると reverse() がどちらを返すか分からなくなるので、
# 名前とパスは1対1に保つ。
urlpatterns = [
    path('earthquake/', views.earthquake_data_view, name='earthquake_data'),
    path('mypage/', mypage_view, name='mypage'),
    path('search/', views.earthquake_search, name='earthquake_search'),
    path('signup/', views.signup_view, name='signup'),
    path('history/delete/<int:history_id>/', views.delete_history, name='delete_history'),
]







