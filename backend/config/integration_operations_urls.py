from django.urls import path
from mailroom import integration_operations as api

urlpatterns = [
    path('v1/dashboard/', api.Dashboard.as_view()),
    path('v1/inbox/', api.Inbox.as_view()),
    path('v1/inbox/<uuid:identifier>/', api.Inbox.as_view()),
    path('v1/inbox/<uuid:identifier>/replies/', api.Reply.as_view()),
    path('v1/queue/', api.Queue.as_view()),
    path('v1/queue/<uuid:identifier>/resolve/', api.Resolve.as_view()),
    path('v1/bounces/', api.Bounces.as_view()),
    path('v1/bounces/recover-all/', api.BounceAction.as_view(), {'action': 'recover-all'}),
    path('v1/bounces/<uuid:identifier>/', api.Bounces.as_view()),
    path('v1/bounces/<uuid:identifier>/<str:action>/', api.BounceAction.as_view()),
    path('v1/suppressions/', api.Suppressions.as_view()),
]
urlpatterns += [
    path('v1/email/render/', api.Render.as_view()),
    path('v1/audience/preview/', api.Audience.as_view()),
    path('v1/campaigns/<uuid:identifier>/recipients/', api.Recipients.as_view()),
]
urlpatterns += [
    path('v1/campaigns/<uuid:identifier>/recipients/export/', api.RecipientExport.as_view()),
    path('v1/groups/<uuid:identifier>/contacts/<uuid:contact_id>/', api.GroupContact.as_view()),
]


urlpatterns += [path('v1/groups/<uuid:identifier>/export/', api.GroupExport.as_view())]
