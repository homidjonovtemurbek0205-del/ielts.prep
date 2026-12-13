from django.urls import path

from .consumers import SpeakingConsumer


websocket_urlpatterns = [
    path("ws/speaking/", SpeakingConsumer.as_asgi()),
]
