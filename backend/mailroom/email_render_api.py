"""Use the delivery sanitizer/inliner for authenticated email previews."""
from rest_framework import serializers
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from .transport import render_html


class PreviewThrottle(UserRateThrottle):
    rate = '120/minute'
    scope = 'email_render'


class PreviewSerializer(serializers.Serializer):
    html = serializers.CharField(max_length=200000, allow_blank=True)
    css = serializers.CharField(max_length=100000, allow_blank=True, default='')


@api_view(['POST'])
@throttle_classes([PreviewThrottle])
def preview(request):
    data = PreviewSerializer(data=request.data)
    data.is_valid(raise_exception=True)
    return Response({'html': render_html(data.validated_data['html'], data.validated_data['css'], {})})
