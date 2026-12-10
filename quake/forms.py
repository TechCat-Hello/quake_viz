from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
import datetime


class CustomUserCreationForm(UserCreationForm):
    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={'class': 'form-control'})
    )

    class Meta:
        model = User
        fields = ("username", "email", "password1", "password2")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].widget.attrs.update({'class': 'form-control'})
        self.fields['password1'].widget.attrs.update({'class': 'form-control'})
        self.fields['password2'].widget.attrs.update({'class': 'form-control'})


    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user

# ---- 地震検索フォーム ----

# マグニチュードの初期値。フォームとビュー（パラメータ省略時の既定値）で
# 同じ値を使うため、ここで一度だけ定義する。
# 上限は10.0。以前は7.0で、M7超の地震（2011年東北地方太平洋沖 M9.1、
# 2024年能登半島 M7.5 など25年間で34件）が初期状態ではひとつも表示されず、
# しかも件数を抑える効果もほぼ無かった（2011年で5,776件→5,771件）。
DEFAULT_MIN_MAGNITUDE = 3.0
DEFAULT_MAX_MAGNITUDE = 10.0

PREFECTURE_CHOICES = [
    ('全国', '全国'),
    ('北海道', '北海道'), ('青森県', '青森県'), ('岩手県', '岩手県'),
    ('宮城県', '宮城県'), ('秋田県', '秋田県'), ('山形県', '山形県'),
    ('福島県', '福島県'), ('茨城県', '茨城県'), ('栃木県', '栃木県'),
    ('群馬県', '群馬県'), ('埼玉県', '埼玉県'), ('千葉県', '千葉県'),
    ('東京都', '東京都'), ('神奈川県', '神奈川県'), ('新潟県', '新潟県'),
    ('富山県', '富山県'), ('石川県', '石川県'), ('福井県', '福井県'),
    ('山梨県', '山梨県'), ('長野県', '長野県'), ('岐阜県', '岐阜県'),
    ('静岡県', '静岡県'), ('愛知県', '愛知県'), ('三重県', '三重県'),
    ('滋賀県', '滋賀県'), ('京都府', '京都府'), ('大阪府', '大阪府'),
    ('兵庫県', '兵庫県'), ('奈良県', '奈良県'), ('和歌山県', '和歌山県'),
    ('鳥取県', '鳥取県'), ('島根県', '島根県'), ('岡山県', '岡山県'),
    ('広島県', '広島県'), ('山口県', '山口県'), ('徳島県', '徳島県'),
    ('香川県', '香川県'), ('愛媛県', '愛媛県'), ('高知県', '高知県'),
    ('福岡県', '福岡県'), ('佐賀県', '佐賀県'), ('長崎県', '長崎県'),
    ('熊本県', '熊本県'), ('大分県', '大分県'), ('宮崎県', '宮崎県'),
    ('鹿児島県', '鹿児島県'), ('沖縄県', '沖縄県'),
]

# 1900年から2100年までの年の選択肢
YEAR_CHOICES = [(str(y), str(y)) for y in range(1900, 2101)]

class EarthquakeSearchForm(forms.Form):
    year = forms.ChoiceField(choices=YEAR_CHOICES, label='年', required=True)
    min_magnitude = forms.FloatField(
        label='最小マグニチュード',
        widget=forms.NumberInput(attrs={
            'type': 'range',
            'min': '0.0',
            'max': '10.0',
            'step': '0.1',
            'oninput': 'document.getElementById("min_mag_val").innerText = this.value;',
            'class': 'form-range mb-4'
        }),
        initial=DEFAULT_MIN_MAGNITUDE
    )

    max_magnitude = forms.FloatField(
        label='最大マグニチュード',
        widget=forms.NumberInput(attrs={
            'type': 'range',
            'min': '0.0',
            'max': '10.0',
            'step': '0.1',
            'oninput': 'document.getElementById("max_mag_val").innerText = this.value;',
            'class': 'form-range mb-4'
        }),
        initial=DEFAULT_MAX_MAGNITUDE
    )

    prefecture = forms.ChoiceField(
        choices=PREFECTURE_CHOICES,
        required=False,
        label='都道府県',
        widget=forms.Select(attrs={
            'class': 'form-select mb-4'
        })
    )


