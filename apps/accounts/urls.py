from django.urls import path
from accounts.views import (
    CSRFTokenView,
    CookieTokenRefreshView,
    CurrentUserView,
    EmailTokenObtainPairView,
    LogoutView,
    RegisterView,
)

app_name = 'accounts'

urlpatterns = [
    path('csrf/', CSRFTokenView.as_view(), name='csrf'),
    path('register/', RegisterView.as_view(), name='register'),
    path('login/', EmailTokenObtainPairView.as_view(), name='login'),
    path('token/refresh/', CookieTokenRefreshView.as_view(), name='token_refresh'),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('me/', CurrentUserView.as_view(), name='current_user'),
]
