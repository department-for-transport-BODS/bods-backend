"""
Data Quality tests
"""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from common_layer.database.client import SqlDB
from common_layer.database.models import (
    DataQualityPTIObservation,
    DataQualitySchemaViolation,
    ETLErrorCode,
    FileProcessingResult,
    PipelineErrorCode,
    TaskState,
)
from common_layer.database.repos import (
    DataQualityPTIObservationRepo,
    OrganisationDatasetRevisionRepo,
    add_schema_violations_to_db,
    create_violation_from_parse_error,
    format_violation_details,
)
from common_layer.database.repos.operation_decorator import SQLDBClientError
from common_layer.database.repos.repo_data_quality import (
    SCHEMA_VIOLATION_DETAILS_MAX_LENGTH,
)
from common_layer.exceptions import SchemaViolationsFound
from lxml import etree
from lxml.etree import _Element  # type: ignore
from pti.app.models.models_pti import PtiObservation, PtiRule, PtiViolation
from sqlalchemy.exc import SQLAlchemyError

from common_lambdas.schema_check.app.constants import XMLSchemaType
from common_lambdas.schema_check.app.schema_check import lambda_handler
from common_lambdas.schema_check.app.schema_loader import load_schema
from tests.factories.database.organisation import OrganisationDatasetRevisionFactory


@pytest.fixture(name="pti_violations")
def pti_violation_test_data() -> list[PtiViolation]:
    """
    Create sample PTI violations for testing.
    """
    rule_1 = PtiRule(test="some_test_1")
    rule_2 = PtiRule(test="some_test_2")

    observation_1 = PtiObservation(
        details="Violation 1",
        category="A",
        service_type="Type1",
        reference="Ref1",
        context="Context1",
        number=101,
        rules=[rule_1, rule_2],
    )

    observation_2 = PtiObservation(
        details="Violation 2",
        category="B",
        service_type="Type2",
        reference="Ref2",
        context="Context2",
        number=102,
        rules=[rule_1],
    )

    return [
        PtiViolation(
            line=10, filename="file1.xml", name="Element1", observation=observation_1
        ),
        PtiViolation(
            line=20, filename="file2.xml", name="Element2", observation=observation_2
        ),
    ]


def test_pti_observation_repo_create_from_violations(
    pti_violations: list[PtiViolation], test_db: SqlDB
):
    """
    Test inserting observations from Violations
    """

    dataset_revision = OrganisationDatasetRevisionFactory.create()
    inserted_revision = OrganisationDatasetRevisionRepo(test_db).insert(
        dataset_revision
    )
    revision_id = inserted_revision.id

    repo = DataQualityPTIObservationRepo(test_db)

    observations = [
        PtiViolation.make_observation(revision_id, violation)
        for violation in pti_violations
    ]
    result = repo.bulk_insert(observations)
    assert len(result) == len(pti_violations)
    with test_db.session_scope() as session:
        observations = (
            session.query(DataQualityPTIObservation)
            .filter_by(revision_id=revision_id)
            .all()
        )
        assert len(observations) == len(pti_violations), "new records created"

        for record, violation in zip(observations, pti_violations):
            assert record.revision_id == revision_id
            assert record.line == violation.line
            assert record.filename == violation.filename
            assert record.element == violation.name
            assert record.details == violation.observation.details
            assert record.category == violation.observation.category
            assert record.reference == violation.observation.reference


def test_pti_observation_repo_create_from_violations_handles_empty_violations(
    test_db: SqlDB,
):
    """
    Test Handling Empty Violations
    """
    revision_id = 456

    repo = DataQualityPTIObservationRepo(test_db)
    observations = [
        PtiViolation.make_observation(revision_id, violation) for violation in []
    ]
    result = repo.bulk_insert(observations)
    assert result == []
    with test_db.session_scope() as session:
        records = (
            session.query(DataQualityPTIObservation)
            .filter_by(revision_id=revision_id)
            .all()
        )
        assert len(records) == 0


def test_create_observations_handles_error(
    pti_violations: list[PtiViolation], test_db: SqlDB
):
    """Tests error handling during PTI observation creation."""
    repo = DataQualityPTIObservationRepo(test_db)
    mock_session = MagicMock()
    mock_session.return_value.__enter__.return_value.add.side_effect = SQLAlchemyError(
        "Test error"
    )

    with (
        patch.object(test_db, "session_scope", mock_session),
        pytest.raises(SQLDBClientError),
    ):
        observations = [
            PtiViolation.make_observation(789, violation)
            for violation in pti_violations
        ]
        repo.bulk_insert(observations)

    # Verify rollback occurred
    with test_db.session_scope() as session:
        record_count = (
            session.query(DataQualityPTIObservation).filter_by(revision_id=789).count()
        )
        assert record_count == 0


AUTHORITY_NAMES = ", ".join(f"'Authority{i}'" for i in range(185))
AUTHORITY_NAME_ENUM_MESSAGE = (
    "Element '{http://www.transxchange.org.uk/}AuthorityName': "
    "[facet 'enumeration'] The value 'TransportforWales' is not an element "
    f"of the set {{{AUTHORITY_NAMES}}}."
)
NETEX_VALUES = ", ".join(f"'UK_PI_{i}'" for i in range(300))
NETEX_REF_ENUM_MESSAGE = (
    "Element '{http://www.netex.org.uk/netex}TypeOfFrameRef', attribute 'ref': "
    "[facet 'enumeration'] The value 'UK_PI_BAD' is not an element "
    f"of the set {{{NETEX_VALUES}}}."
)


@pytest.mark.parametrize(
    "message, expected",
    [
        pytest.param(
            AUTHORITY_NAME_ENUM_MESSAGE,
            "Element '{http://www.transxchange.org.uk/}AuthorityName': "
            "[facet 'enumeration'] The value 'TransportforWales' is not an element "
            "of the set of 185 allowed values.",
            id="Enumeration allowed values removed",
        ),
        pytest.param(
            "Element 'Journey': This element is not expected.",
            "Element 'Journey': This element is not expected.",
            id="Short message unchanged",
        ),
        pytest.param(
            "Element 'Activity': [facet 'enumeration'] The value 'invalid' "
            "is not an element of the set {'pickUp', 'setDown'}.",
            "Element 'Activity': [facet 'enumeration'] The value 'invalid' "
            "is not an element of the set {'pickUp', 'setDown'}.",
            id="Short enumeration unchanged",
        ),
        pytest.param(
            "x" * SCHEMA_VIOLATION_DETAILS_MAX_LENGTH,
            "x" * SCHEMA_VIOLATION_DETAILS_MAX_LENGTH,
            id="Message at column limit unchanged",
        ),
    ],
)
def test_format_violation_details(message: str, expected: str):
    """
    Test schema violation details are shortened to fit the details column
    """
    result = format_violation_details(message)

    assert result == expected
    assert len(result) <= SCHEMA_VIOLATION_DETAILS_MAX_LENGTH


def test_format_violation_details_keeps_start_and_end_of_long_message():
    """
    Test a message too long to summarise keeps its start and the reason at the end
    """
    start = (
        "Element '{http://www.netex.org.uk/netex}TypeOfFrameRef', attribute 'ref': '"
    )
    end = "' is not a valid value of the atomic type 'xsd:NMTOKEN'."

    result = format_violation_details(start + "x" * 3000 + end)

    assert len(result) == SCHEMA_VIOLATION_DETAILS_MAX_LENGTH
    assert result.startswith(start + "xxx")
    assert result.endswith("xxx" + end)
    assert result.count(" [...] ") == 1


def test_format_violation_details_shortens_real_authority_name_message():
    """
    Test the real TxC 2.4 AuthorityName message, which lists every allowed name,
    is replaced with a count of the allowed values
    """
    root = load_txc_with_circulated_authorities(
        b"<CirculatedAuthority><AuthorityName>TransportforWales</AuthorityName>"
        b"</CirculatedAuthority>"
    )
    schema = load_schema(XMLSchemaType.TRANSXCHANGE, "2.4")
    assert not schema.validate(root)
    messages = [
        error.message
        for error in schema.error_log
        if "TransportforWales" in error.message
    ]
    assert len(messages) == 1
    assert len(messages[0]) > SCHEMA_VIOLATION_DETAILS_MAX_LENGTH

    assert format_violation_details(messages[0]) == (
        "Element '{http://www.transxchange.org.uk/}AuthorityName': "
        "[facet 'enumeration'] The value 'TransportforWales' is not an element "
        "of the set of 154 allowed values."
    )


def test_format_violation_details_keeps_netex_attribute_and_value():
    """
    Test a long NeTEx enumeration message keeps the attribute and invalid value
    """
    result = format_violation_details(NETEX_REF_ENUM_MESSAGE)

    assert result == (
        "Element '{http://www.netex.org.uk/netex}TypeOfFrameRef', attribute 'ref': "
        "[facet 'enumeration'] The value 'UK_PI_BAD' is not an element "
        "of the set of 300 allowed values."
    )


@pytest.mark.parametrize(
    "message",
    [
        pytest.param(AUTHORITY_NAME_ENUM_MESSAGE, id="Enumeration message"),
        pytest.param(NETEX_REF_ENUM_MESSAGE, id="NeTEx enumeration message"),
        pytest.param("Element 'Foo': " + "x" * 3000, id="Message cut to fit"),
    ],
)
def test_format_violation_details_is_idempotent(message: str):
    """
    Test shortening an already shortened message changes nothing
    """
    once = format_violation_details(message)

    assert format_violation_details(once) == once


def test_create_violation_from_parse_error_truncates_long_message():
    """
    Test long parse error messages are truncated to fit the details column
    """
    exc = Exception()
    exc.msg = "x" * 3000  # type: ignore[attr-defined]
    exc.lineno = 5  # type: ignore[attr-defined]

    violation = create_violation_from_parse_error(exc, 1, "file.xml")

    assert len(violation.details) == SCHEMA_VIOLATION_DETAILS_MAX_LENGTH
    assert violation.line == 5


def insert_revision(test_db: SqlDB) -> int:
    """Insert a dataset revision for violations to reference"""
    return (
        OrganisationDatasetRevisionRepo(test_db)
        .insert(OrganisationDatasetRevisionFactory.create())
        .id
    )


def test_long_non_enumeration_violation_saves_to_details_column(test_db: SqlDB):
    """
    Test a long message that can only be truncated fits the real details column
    """
    revision_id = insert_revision(test_db)
    exc = Exception()
    exc.msg = (  # type: ignore[attr-defined]
        "Element 'Foo': " + "invalid content " * 300 + "This element is not expected."
    )

    add_schema_violations_to_db(
        test_db, [create_violation_from_parse_error(exc, revision_id, "file.xml")]
    )

    with test_db.session_scope() as session:
        violation = (
            session.query(DataQualitySchemaViolation)
            .filter_by(revision_id=revision_id)
            .one()
        )
        assert violation.details.startswith("Element 'Foo': invalid content")
        assert violation.details.endswith("This element is not expected.")
        assert " [...] " in violation.details


def test_add_schema_violations_to_db_saves_long_message(test_db: SqlDB):
    """
    Test a 3,000 character message passed straight to add_schema_violations_to_db
    is shortened to fit the real details column instead of failing the insert
    """
    revision_id = insert_revision(test_db)
    message = "Element 'Foo': " + "x" * 2955 + " This element is not expected."
    assert len(message) == 3000
    violation = DataQualitySchemaViolation(
        filename="file.xml",
        line=1,
        details=message,
        created=datetime.now(UTC),
        revision_id=revision_id,
    )

    add_schema_violations_to_db(test_db, [violation])

    with test_db.session_scope() as session:
        saved = (
            session.query(DataQualitySchemaViolation)
            .filter_by(revision_id=revision_id)
            .one()
        )
        assert len(saved.details) == SCHEMA_VIOLATION_DETAILS_MAX_LENGTH
        assert saved.details.startswith("Element 'Foo': xxx")
        assert saved.details.endswith("xxx This element is not expected.")


TXC_FILE = (
    Path(__file__).resolve().parents[4]
    / "timetables_etl/pti/validators/data/lines/bodp3613lineidpass.xml"
)


def load_txc_with_circulated_authorities(authorities: bytes) -> _Element:
    """Load a valid TxC 2.4 file with its CirculatedAuthority entries replaced"""
    xml = TXC_FILE.read_bytes()
    line_ref = b"<LineRef>l_1</LineRef>"
    authority = (
        b"<CirculatedAuthority>\n\t\t\t\t\t<AuthorityName>Bristol</AuthorityName>"
        b"\n\t\t\t\t</CirculatedAuthority>"
    )
    assert xml.count(line_ref) == 4
    assert xml.count(authority) == 1
    xml = xml.replace(line_ref, b"<LineRef>ABC:FIN50:L1:summer</LineRef>")
    return etree.fromstring(xml.replace(authority, authorities))


def run_schema_check(test_db: SqlDB, root: _Element, object_key: str) -> int:
    """Run the schema check lambda on a parsed file and return the revision id"""
    revision_id = insert_revision(test_db)
    event = {
        "DatasetRevisionId": revision_id,
        "Bucket": "test-bucket",
        "ObjectKey": object_key,
    }
    module = "common_lambdas.schema_check.app.schema_check"
    with (
        patch(f"{module}.SqlDB", return_value=test_db),
        patch("common_layer.db.file_processing_result.SqlDB", return_value=test_db),
        patch(f"{module}.parse_xml_from_s3", return_value=root),
        pytest.raises(SchemaViolationsFound),
    ):
        lambda_handler(event, MagicMock())
    return revision_id


def test_invalid_authority_saves_violation_and_records_schema_error(test_db: SqlDB):
    """Validate a real XML file and store its violation and processing result."""
    root = load_txc_with_circulated_authorities(
        b"<CirculatedAuthority><AuthorityName>TransportforWales</AuthorityName>"
        b"</CirculatedAuthority>"
    )
    schema = load_schema(XMLSchemaType.TRANSXCHANGE, "2.4")
    assert not schema.validate(root)
    assert any(
        "TransportforWales" in error.message
        and len(error.message) > SCHEMA_VIOLATION_DETAILS_MAX_LENGTH
        for error in schema.error_log
    )

    revision_id = run_schema_check(test_db, root, "uploads/invalid-authority.xml")

    with test_db.session_scope() as session:
        violation = (
            session.query(DataQualitySchemaViolation)
            .filter_by(revision_id=revision_id)
            .one()
        )
        result, error = (
            session.query(FileProcessingResult, PipelineErrorCode)
            .join(PipelineErrorCode)
            .filter(FileProcessingResult.revision_id == revision_id)
            .one()
        )
        assert violation.filename == "invalid-authority.xml"
        assert "TransportforWales" in violation.details
        assert (
            "is not an element of the set of 154 allowed values." in violation.details
        )
        assert len(violation.details) <= SCHEMA_VIOLATION_DETAILS_MAX_LENGTH
        assert result.status == TaskState.FAILURE
        assert error.error == ETLErrorCode.SCHEMA_ERROR.value


def test_each_invalid_circulated_authority_saves_its_own_violation(test_db: SqlDB):
    """
    Test only invalid AuthorityNames produce violations, one row per name,
    while valid names and UnverifiedAuthorityName produce nothing
    """
    authorities = [
        b"<AuthorityName>WestYorkshireCA</AuthorityName>",
        b"<AuthorityName>Bristol</AuthorityName>",
        b"<AuthorityName>GreaterManchesterMCA</AuthorityName>",
        b"<AuthorityName>Wrexham</AuthorityName>",
        b"<UnverifiedAuthorityName>Any Council</UnverifiedAuthorityName>",
    ]
    root = load_txc_with_circulated_authorities(
        b"\n".join(
            b"<CirculatedAuthority>" + name + b"</CirculatedAuthority>"
            for name in authorities
        )
    )

    revision_id = run_schema_check(test_db, root, "uploads/many-authorities.xml")

    with test_db.session_scope() as session:
        violations = (
            session.query(DataQualitySchemaViolation)
            .filter_by(revision_id=revision_id)
            .order_by(DataQualitySchemaViolation.line)
            .all()
        )
        assert [(v.line, v.details) for v in violations] == [
            (
                line,
                "Element '{http://www.transxchange.org.uk/}AuthorityName': "
                f"[facet 'enumeration'] The value '{name}' is not an element "
                "of the set of 154 allowed values.",
            )
            for line, name in [(525, "WestYorkshireCA"), (527, "GreaterManchesterMCA")]
        ]
