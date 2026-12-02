from django.urls import path
from mailroom import api

urlpatterns = [
    path('api/session/', api.session), path('api/login/', api.Login.as_view()),
    path('api/logout/', api.sign_out), path('api/state/', api.state),
    path('api/mutate/', api.mutate), path('api/senders/<uuid:identifier>/test/', api.test_sender),
    path('api/groups/<uuid:identifier>/delete/', api.delete_group),
    path('api/conversations/<uuid:identifier>/reply/', api.reply),
    path('api/unsubscribe/<uuid:token>/', api.unsubscribe), path('api/health/', api.health),
]
