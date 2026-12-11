from django.contrib import admin
from django.urls import path, include
from django.shortcuts import redirect
from django.contrib.auth import views as auth_views
from decouple import config

# 管理画面のパスは環境変数で差し替えられるようにする。
# 公開中のポートフォリオなので、既定の /admin/ のままだと
# ログイン画面の所在が誰にでも分かる（Djangoに試行回数の制限は無い）。
# ADMIN_URL を設定しなければ従来どおり 'admin/' なので、開発環境は影響を受けない。
ADMIN_URL = config('ADMIN_URL', default='admin').strip('/') + '/'

urlpatterns = [
    path(ADMIN_URL, admin.site.urls),
    path('', lambda request: redirect('earthquake_data')),

    # 認証まわりはここに集約する。アプリ本体のルートは quake.urls 側。
    # テンプレートは quakeapp/templates/registration/ の既定名を使う。
    path('login/', auth_views.LoginView.as_view(template_name='login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(next_page='/login/'), name='logout'),
    path('password_reset/', auth_views.PasswordResetView.as_view(), name='password_reset'),
    path('password_reset/done/', auth_views.PasswordResetDoneView.as_view(), name='password_reset_done'),
    path('reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(), name='password_reset_confirm'),
    path('reset/done/', auth_views.PasswordResetCompleteView.as_view(), name='password_reset_complete'),

    path('', include('quake.urls')),
]



