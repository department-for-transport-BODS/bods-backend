"""
SQL Alchemy Repos for Tables prefixed with data_quality_
"""

import re
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import String
from structlog.stdlib import get_logger

from ..client import SqlDB
from ..models import (
    DataQualityPostSchemaViolation,
    DataQualityPTIObservation,
    DataQualityPTIValidationResult,
    DataQualitySchemaViolation,
)
from .operation_decorator import handle_repository_errors
from .repo_common import BaseRepositoryWithId

logger = get_logger()

SCHEMA_VIOLATION_DETAILS_MAX_LENGTH: int = (
    cast(String, DataQualitySchemaViolation.__table__.c["details"].type).length or 1024
)
_ENUM_SET_PATTERN = re.compile(
    r"\s*is not an element of the set \{(.*)\}\.?", re.DOTALL
)
_ENUM_VALUE_PATTERN = re.compile(r"'[^']*'")


def _summarise_enum_set(match: re.Match[str]) -> str:
    count = len(_ENUM_VALUE_PATTERN.findall(match.group(1)))
    allowed = f"{count} allowed values" if count else "allowed values"
    return f" is not an element of the set of {allowed}."


def format_violation_details(message: str) -> str:
    """
    Shorten enumeration messages and truncate details to fit the
    data_quality_schemaviolation.details column
    """
    if len(message) > SCHEMA_VIOLATION_DETAILS_MAX_LENGTH:
        message = _ENUM_SET_PATTERN.sub(_summarise_enum_set, message)
        if len(message) > SCHEMA_VIOLATION_DETAILS_MAX_LENGTH:
            message = message[: SCHEMA_VIOLATION_DETAILS_MAX_LENGTH - 3] + "..."
    return message


class DataQualitySchemaViolationRepo(BaseRepositoryWithId[DataQualitySchemaViolation]):
    """Repository for managing Data Quality Schema Violation entities"""

    def __init__(self, db: SqlDB):
        super().__init__(db, DataQualitySchemaViolation)

    @handle_repository_errors
    def get_by_revision_id(
        self, revision_id: int
    ) -> list[DataQualitySchemaViolation] | None:
        """
        Retrieve all DataQualityPostSchemaViolation for a specific revision
        """
        statement = self._build_query().where(self._model.revision_id == revision_id)
        return self._fetch_all(statement)


def create_violation_from_parse_error(
    exc: Exception, revision_id: int, filename: str
) -> DataQualitySchemaViolation:
    """
    Create a DataQualitySchemaViolation from a parse error (XMLSyntaxError or similar).
    Uses defensive getattr because not all exceptions have .lineno or .msg.
    """
    line_number = getattr(exc, "lineno", None)
    message = getattr(exc, "msg", None)

    return DataQualitySchemaViolation(
        filename=filename,
        line=line_number if isinstance(line_number, int) else 0,
        details=format_violation_details(
            message if isinstance(message, str) else str(exc)
        ),
        created=datetime.now(UTC),
        revision_id=revision_id,
    )


def add_schema_violations_to_db(
    db: SqlDB, violations: list[DataQualitySchemaViolation]
) -> list[DataQualitySchemaViolation]:
    """
    Add Schema Violations Found to Database
    """
    if not violations:
        logger.info("No Violations found. Skipping Database Insert of Violations")
        return []
    logger.info("Adding Violations to DB", count=len(violations))
    result = DataQualitySchemaViolationRepo(db).bulk_insert(violations)
    logger.info("Successfully added violations to DB", count=len(result))
    return result


class DataQualityPostSchemaViolationRepo(
    BaseRepositoryWithId[DataQualityPostSchemaViolation]
):
    """Repository for managing Data Quality Post Schema Violation entities"""

    def __init__(self, db: SqlDB):
        super().__init__(db, DataQualityPostSchemaViolation)

    @handle_repository_errors
    def get_by_revision_id(
        self, revision_id: int
    ) -> list[DataQualityPostSchemaViolation] | None:
        """
        Retrieve all DataQualityPostSchemaViolation for a specific revision
        """
        statement = self._build_query().where(self._model.revision_id == revision_id)
        return self._fetch_all(statement)


class DataQualityPTIObservationRepo(BaseRepositoryWithId[DataQualityPTIObservation]):
    """
    DataQuality PTI Observation
    """

    def __init__(self, db: SqlDB):
        super().__init__(db, DataQualityPTIObservation)

    @handle_repository_errors
    def get_by_revision_id(
        self, revision_id: int
    ) -> list[DataQualityPTIObservation] | None:
        """
        Retrieve all DataQualityPostSchemaViolation for a specific revision
        """
        statement = self._build_query().where(self._model.revision_id == revision_id)
        return self._fetch_all(statement)


class DataQualityPTIValidationResultRepo(
    BaseRepositoryWithId[DataQualityPTIValidationResult]
):
    """
    Data Quality PTI Validation Result
    """

    def __init__(self, db: SqlDB):
        super().__init__(db, DataQualityPTIValidationResult)

    @handle_repository_errors
    def get_by_revision_id(
        self, revision_id: int
    ) -> DataQualityPTIValidationResult | None:
        """
        Retrieve all DataQualityPTIValidationResult for a specific revision
        """
        statement = self._build_query().where(self._model.revision_id == revision_id)
        return self._fetch_first(statement)
