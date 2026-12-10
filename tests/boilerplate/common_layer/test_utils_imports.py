"""Import isolation for common utilities."""

import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock

import pytest
from common_layer import notification, utils


def test_hash_utility_does_not_import_notifications():
    root = Path(__file__).resolve().parents[3]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(root / "src" / "boilerplate"), env.get("PYTHONPATH", "")]
    )
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from common_layer.utils import sha1sum; "
                "assert sha1sum(b'test') == "
                "'a94a8fe5ccb19ba61c4c0873d391e987982fbbd3'; "
                "assert 'notifications_python_client' not in sys.modules"
            ),
        ],
        env=env,
        check=True,
    )


def test_failure_email_still_loads_notification_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = MagicMock(last_modified_user_id=1)
    dataset = MagicMock(dataset_type=1)
    user = MagicMock(account_type=0)
    sender = MagicMock()
    monkeypatch.setattr(
        utils, "get_dataset_details", MagicMock(return_value=(revision, dataset))
    )
    monkeypatch.setattr(
        utils, "get_dataset_pti_compliance", MagicMock(return_value=True)
    )
    monkeypatch.setattr(
        utils, "get_dataset_base_url", MagicMock(return_value="https://example.com")
    )
    repo = MagicMock()
    repo.require_by_id.return_value = user
    monkeypatch.setattr(utils, "UsersUserRepo", MagicMock(return_value=repo))
    monkeypatch.setattr(
        notification, "get_notifications", MagicMock(return_value=sender)
    )

    utils.send_failure_email(MagicMock(), 1)

    sender.send_data_endpoint_validation_error_notification.assert_called_once()
