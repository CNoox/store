from rest_framework.exceptions import APIException
from rest_framework import status


class AuthError(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = 'Authentication credentials were not provided.'
    default_code = 'AUTH_ERROR'