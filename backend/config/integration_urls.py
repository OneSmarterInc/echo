from django.urls import path, include
from mailroom import integration_api as api

urlpatterns = [
    path('integration-keys/', api.KeyManagement.as_view()),
    path('integration-keys/<uuid:identifier>/revoke/', api.KeyRevoke.as_view()),
    path('v1/campaigns/<uuid:identifier>/status/', api.CampaignStatus.as_view()),
    path('v1/campaigns/<uuid:identifier>/messages/', api.CampaignMessages.as_view()),
    path('v1/campaigns/<uuid:identifier>/tests/', api.CampaignTest.as_view()),
    path('v1/campaigns/<uuid:identifier>/actions/<str:action>/', api.CampaignAction.as_view()),
    path('v1/tests/<uuid:identifier>/', api.TestStatus.as_view()),
    path('v1/groups/<uuid:identifier>/contacts/', api.GroupContacts.as_view()),
    path('v1/senders/<uuid:identifier>/test/', api.SenderTest.as_view()),
]
for kind in ['senders', 'groups', 'templates', 'campaigns']:
    urlpatterns += [path(f'v1/{kind}/', api.Resources.as_view(), {'kind': kind}),
                    path(f'v1/{kind}/<uuid:identifier>/', api.Resources.as_view(), {'kind': kind})]

urlpatterns += [path('v1/docs/', api.IntegrationDocs.as_view()), path('v1/docs/download/', api.IntegrationDocsDownload.as_view()), path('v1/schema/', api.IntegrationSchema.as_view())]

urlpatterns += [path('', include('config.integration_operations_urls'))]
