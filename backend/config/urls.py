from django.urls import path
from mailroom import mfa, dashboard_api, api, planning_api, read_api, operations, tracking, maintenance_api

urlpatterns = [
    path('api/campaigns/<uuid:identifier>/<str:action>/', maintenance_api.campaign_action),
    path('api/groups/<uuid:identifier>/contacts/', maintenance_api.add_group_contact),
    path("api/login/totp/", mfa.VerifyFactor.as_view()),
    path("api/dashboard/", dashboard_api.dashboard),
    path("api/recipient-groups/", dashboard_api.groups),
    path('api/account/password/', maintenance_api.change_password),
    path('api/queue/<uuid:identifier>/resolve/', maintenance_api.resolve_uncertain),
    path('api/contacts/<uuid:identifier>/delete/', maintenance_api.remove_contact),
    path('api/suppressions/remove/', maintenance_api.remove_suppression),
    path("api/tracking/pixel/<str:token>.gif", tracking.pixel),
    path("api/operations/health/", operations.health),
    path('api/view/', read_api.change_view),
    path('api/read/<str:kind>/<uuid:identifier>/contacts/', read_api.contacts_page),
    path('api/read/<str:kind>/<uuid:identifier>/export/', read_api.export_contacts),
    path('api/read/conversations/<uuid:identifier>/messages/', read_api.message_page),
    path("api/audience/preview/", planning_api.preview_audience),
    path('api/session/', api.session), path('api/login/', api.Login.as_view()),
    path('api/logout/', api.sign_out), path('api/state/', api.state),
    path('api/mutate/', api.mutate), path('api/senders/<uuid:identifier>/test/', api.test_sender),
    path('api/groups/<uuid:identifier>/delete/', api.delete_group),
    path('api/conversations/<uuid:identifier>/reply/', api.reply),
    path('api/unsubscribe/<uuid:token>/', api.unsubscribe), path('api/health/', api.health),
]
