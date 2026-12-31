from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from .models import UserTokenModel,ProfileAvatarModel

from datetime import timedelta

from django.conf import settings
import os

@receiver(post_save, sender=UserTokenModel)
def create_userToken(sender, instance, created=False, **kwargs):
    if created:
        expires_at = instance.created_at + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
        instance.expires_at = expires_at
        instance.save()

@receiver(pre_save, sender=ProfileAvatarModel)
def delete_avatar(sender, instance, **kwargs):
    if not instance.pk:
        return
    old_image = ProfileAvatarModel.objects.filter(
        pk=instance.pk
    ).values_list('image', flat=True).first()
    if old_image and old_image != instance.image.name:
        instance.image.storage.delete(old_image)