from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import Institution
from .services.institutions import resolve_institution


class InstitutionSerializer(serializers.ModelSerializer):
    shortName = serializers.CharField(source="short_name")
    eng = serializers.CharField(source="english_name")

    class Meta:
        model = Institution
        fields = (
            "id",
            "value",
            "label",
            "code",
            "shortName",
            "eng",
            "type",
            "location",
        )


class CurrentUserSerializer(serializers.ModelSerializer):
    institution = InstitutionSerializer(read_only=True)
    institution_id = serializers.IntegerField(
        write_only=True, required=False, allow_null=True, min_value=1
    )
    institution_label = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        max_length=255,
    )

    class Meta:
        model = get_user_model()
        fields = (
            "id",
            "email",
            "first_name",
            "last_name",
            "institution",
            "institution_id",
            "institution_label",
        )
        # Names come from Authentik at every sign-in.
        read_only_fields = ("id", "email", "first_name", "last_name")

    def validate(self, attrs):
        has_institution_id = "institution_id" in attrs
        has_institution_label = "institution_label" in attrs
        if self.partial and not has_institution_id and not has_institution_label:
            return attrs

        institution_id = attrs.pop("institution_id", None)
        institution_label = attrs.pop("institution_label", None)
        try:
            if (
                self.instance is not None
                and institution_id
                and institution_id == self.instance.institution_id
                and not institution_label
            ):
                # Existing affiliations remain usable while staff review them.
                attrs["institution"] = self.instance.institution
            else:
                attrs["institution"] = (
                    resolve_institution(
                        institution_id=institution_id,
                        institution_label=institution_label,
                    )
                    if institution_id or institution_label
                    else None
                )
        except Institution.DoesNotExist as error:
            raise serializers.ValidationError(
                {"institution_id": "Select an available institution."}
            ) from error
        except DjangoValidationError as error:
            raise serializers.ValidationError(
                {"institution": error.messages}
            ) from error
        return attrs
