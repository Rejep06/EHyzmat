from typing import TypedDict
from uuid import uuid4

from django.http import HttpRequest, JsonResponse
from rest_framework.exceptions import APIException


class DomainError(APIException):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        fields: dict[str, object] | None = None,
        retryable: bool = False,
    ) -> None:
        self.status_code = status_code
        self.error_code = code
        self.message = message
        self.fields = fields
        self.retryable = retryable
        super().__init__(detail=message, code=code)


class ErrorDetails(TypedDict):
    code: str
    message: str
    fields: dict[str, object]
    request_id: str
    retryable: bool


class ErrorEnvelope(TypedDict):
    error: ErrorDetails


def error_payload(
    request: HttpRequest,
    code: str,
    message: str,
    *,
    fields: dict[str, object] | None = None,
    retryable: bool = False,
) -> ErrorEnvelope:
    return {
        "error": {
            "code": code,
            "message": message,
            "fields": {} if fields is None else fields,
            "request_id": getattr(request, "request_id", None) or str(uuid4()),
            "retryable": retryable,
        },
    }


def bad_request(request, exception):
    return JsonResponse(error_payload(request, "BAD_REQUEST", "Некорректный запрос."), status=400)


def not_found(request, exception):
    return JsonResponse(error_payload(request, "NOT_FOUND", "Ресурс не найден."), status=404)


def csrf_failure(request, reason=""):
    return JsonResponse(
        error_payload(request, "CSRF_FAILED", "Недействительное подтверждение запроса."),
        status=403,
    )


def server_error(request):
    return JsonResponse(
        error_payload(request, "INTERNAL_ERROR", "Внутренняя ошибка сервера."), status=500
    )


def api_exception_handler(exc, context):
    from rest_framework.views import exception_handler

    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(exc, DomainError):
        response.data = error_payload(
            context["request"],
            exc.error_code,
            exc.message,
            fields=exc.fields,
            retryable=exc.retryable,
        )
        return response

    code, message = {
        400: ("BAD_REQUEST", "Некорректный запрос."),
        401: ("AUTH_REQUIRED", "Требуется вход в аккаунт."),
        403: ("FORBIDDEN_SCOPE", "Действие недоступно."),
        404: ("NOT_FOUND", "Ресурс не найден."),
        405: ("METHOD_NOT_ALLOWED", "Метод запроса не поддерживается."),
        406: ("NOT_ACCEPTABLE", "Запрошенный формат ответа не поддерживается."),
        413: ("PAYLOAD_TOO_LARGE", "Размер запроса превышает допустимый предел."),
        415: ("UNSUPPORTED_MEDIA_TYPE", "Формат содержимого не поддерживается."),
        429: ("RATE_LIMITED", "Слишком много запросов."),
    }.get(response.status_code, ("REQUEST_FAILED", "Запрос не выполнен."))
    response.data = error_payload(
        context["request"], code, message, retryable=response.status_code == 429
    )
    return response
