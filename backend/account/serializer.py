import re

from rest_framework import serializers
from .models import UserModel,ProfileModel,ProfileAvatarModel
from django.conf import settings
from cart.serializer import ImageSerializer


class EmailSerializer(serializers.Serializer):
    email = serializers.EmailField()

class EmailOTPSerializer(serializers.Serializer):
    email = serializers.EmailField()
    otp = serializers.CharField(max_length=6)
    def validate_otp(self, otp):
        try:
            if len(otp) == 6:
                return otp
            raise serializers.ValidationError('OTP must be 6 digits.')
        except:
            raise serializers.ValidationError('OTP must be digit.')

class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserModel
        fields = ['id', 'email', 'phone_number', 'is_superuser']

class ProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProfileModel
        fields = '__all__'

class UserListSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(read_only=True)
    first_name = serializers.CharField(source='profile.first_name')
    last_name = serializers.CharField(source='profile.last_name')
    avatar = serializers.SerializerMethodField(source='profile.avatar',required=False)
    is_active = serializers.BooleanField()
    class Meta:
        model = UserModel
        fields = ['id','first_name',
                  'last_name', 'email',
                  'phone_number', 'avatar',
                  'is_active', 'is_superuser',
                  'created_at', 'last_login',
                  'updated_at'
                  ]
    def get_avatar(self,obj):
        avatar = getattr(obj.profile, 'avatar', None)
        if avatar is None or not avatar.image:
            return None
        request = self.context.get("request")
        return {
            'id': avatar.id,
            'image': request.build_absolute_uri(avatar.image.url),
            'alt': 'عکس پروفایل'
        }

    def update(self, instance, validated_data):
        instance.is_active = validated_data.get('is_active', instance.is_active)
        instance.save()
        return instance

class IsactiveSerializer(serializers.Serializer):
    is_active = serializers.BooleanField()

class ProfleUserSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(read_only=True)
    first_name = serializers.CharField(source='profile.first_name')
    last_name = serializers.CharField(source='profile.last_name')
    email = serializers.EmailField(read_only=True)
    image = serializers.ImageField(source='profile.avatar', required=False,write_only=True)
    avatar = serializers.SerializerMethodField(source='profile.avatar',read_only=True)
    last_login = serializers.DateTimeField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)
    class Meta:
        model = UserModel
        fields = ['id','first_name',
                  'last_name', 'email',
                  'phone_number', 'avatar',
                  'created_at','last_login',
                  'updated_at','image'
                  ]

    def get_avatar(self, obj):
        avatar = getattr(obj.profile, 'avatar', None)
        if avatar is None or not avatar.image:
            return None
        request = self.context.get("request")
        return {
            'id': avatar.id,
            'image': request.build_absolute_uri(avatar.image.url),
            'alt': 'عکس پروفایل'
        }

    def update(self, instance, validated_data):
        profile_data = validated_data.pop('profile', {})
        instance.phone_number = validated_data.get('phone_number', instance.phone_number)
        profile = instance.profile
        profile.first_name = profile_data.get('first_name', profile.first_name)
        profile.last_name = profile_data.get('last_name', profile.last_name)
        profile.avatar.image = profile_data.get('avatar', profile.avatar.image)
        instance.save()
        profile.save()
        avatar = profile.avatar
        avatar.save()
        avatar.refresh_from_db()
        return instance

    def validate_avatar(self, avatar):
        image = self.initial_data.getlist('avatar')
        if len(image) > 1:
            raise serializers.ValidationError('Only one image can be uploaded.')
        if avatar.size > settings.MAX_IMAGE_SIZE:
            raise serializers.ValidationError(f'Image size must not exceed {settings.MAX_IMAGE_SIZE_COUNT}MB.')
        return avatar

    def validate_phone_number(self, phone_number):
        if re.fullmatch(r'(9\d{9})', phone_number):
            return phone_number
        if re.fullmatch(r'(09\d{9})', phone_number):
            return phone_number[1:]
        raise serializers.ValidationError('Invalid phone number. It must start with `09` and contain 11 digits, or start with `9` and contain 10 digits.')

    def validate_first_name(self, first_name):
        if not len(first_name) > 2 and not len(first_name) < 100:
            raise serializers.ValidationError('First name must be 2 digits and maximum length is 100 characters.')
        if re.fullmatch(r'^(?:[آ-ی ]+|[A-z ]+)$', first_name):
            return first_name
        raise serializers.ValidationError('Invalid first name. It must contain only letter.')

    def validate_last_name(self, last_name):
        if not len(last_name) > 2 and not len(last_name) < 100:
            raise serializers.ValidationError('Last name must be 2 digits and maximum length is 100 characters.')
        if re.fullmatch(r'^(?:[آ-ی ]+|[A-z ]+)$', last_name):
            return last_name
        raise serializers.ValidationError('Invalid last name. It must contain only letter.')

#=========================== SCHEMA ===========================

class SCHEmailOTPResponseSerializer(serializers.Serializer):
    token = serializers.CharField(read_only=True)

class SCHErrorSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.JSONField()
class SCHErrorResponseSerializer(serializers.Serializer):
    error = SCHErrorSerializer()

class SCHMessageSerializer(serializers.Serializer):
    message = serializers.CharField()
