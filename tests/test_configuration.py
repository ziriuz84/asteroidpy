import os
from configparser import ConfigParser
from pathlib import Path
from unittest.mock import Mock

import platformdirs
import pytest
from astropy.coordinates import Angle
from requests.exceptions import ConnectionError as RequestsConnectionError

import asteroidpy.configuration as cfg


@pytest.fixture()
def tmp_home(monkeypatch, tmp_path):
    """Isolated HOME and platformdirs-style config layout under tmp_path."""

    fake_home = tmp_path / "home"
    fake_home.mkdir(parents=True, exist_ok=True)

    original_expanduser = os.path.expanduser

    def fake_expanduser(path: str) -> str:
        return str(fake_home) if path == "~" else original_expanduser(path)

    monkeypatch.setattr(os.path, "expanduser", fake_expanduser)
    monkeypatch.setattr(
        platformdirs,
        "user_config_dir",
        lambda app_name, appauthor=False, **_kw: os.path.join(
            str(fake_home), ".config", app_name
        ),
    )

    return fake_home


@pytest.fixture()
def fresh_config() -> ConfigParser:
    return ConfigParser()


@pytest.fixture()
def italian_catalog(tmp_home, fresh_config, monkeypatch):
    """Install the packaged ``it`` catalog for the duration of one test.

    ``setup_gettext`` writes ``builtins._``, so the fixture drops it before and
    after the test: no locale may leak into the next one, whose assertions expect
    untranslated msgids.
    """
    import builtins

    from asteroidpy.interface._i18n import setup_gettext

    write_config_file(
        config_file_canonical(tmp_home), create_minimal_config_text(lang="it")
    )
    monkeypatch.delattr(builtins, "_", raising=False)
    setup_gettext(fresh_config)
    try:
        yield fresh_config
    finally:
        if hasattr(builtins, "_"):
            del builtins._


def config_file_canonical(home: os.PathLike) -> str:
    return os.fspath(
        home / ".config" / cfg.APP_NAME / cfg.CONFIG_FILENAME,
    )


def config_file_legacy(home: os.PathLike) -> str:
    return os.fspath(home / cfg.CONFIG_FILENAME)


def read_config_file(path: os.PathLike) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def write_config_file(path: os.PathLike, contents: str) -> None:
    p = os.fspath(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(contents)


def create_minimal_config_text(**overrides) -> str:
    general_lang = overrides.get("lang", "en")
    place = overrides.get("place", "")
    latitude = overrides.get("latitude", "0.0")
    longitude = overrides.get("longitude", "0.0")
    altitude = overrides.get("altitude", "0.0")
    obs_name = overrides.get("obs_name", "")
    observer_name = overrides.get("observer_name", "")
    mpc_code = overrides.get("mpc_code", "500")

    return (
        "[General]\n"
        f"lang = {general_lang}\n\n"
        "[Observatory]\n"
        f"place = {place}\n"
        f"latitude = {latitude}\n"
        f"longitude = {longitude}\n"
        f"altitude = {altitude}\n"
        f"obs_name = {obs_name}\n"
        f"observer_name = {observer_name}\n"
        f"mpc_code = {mpc_code}\n"
    )


def test_save_config_writes_file(tmp_home, fresh_config):
    fresh_config["General"] = {"lang": "en"}
    fresh_config["Observatory"] = {
        "place": "",
        "latitude": "0.0",
        "longitude": "0.0",
        "altitude": "0.0",
        "obs_name": "",
        "observer_name": "",
        "mpc_code": "500",
    }

    cfg.save_config(fresh_config)

    path = config_file_canonical(tmp_home)
    assert os.path.exists(path)
    text = read_config_file(path)
    assert "[General]" in text and "[Observatory]" in text


def test_change_language_updates_file(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home), create_minimal_config_text(lang="en")
    )
    cfg.change_language(fresh_config, "it")

    new_text = read_config_file(config_file_canonical(tmp_home))
    assert "lang = it" in new_text


def test_change_obs_coords_updates_file(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(place="Old", latitude="1.0", longitude="2.0"),
    )

    cfg.change_obs_coords(fresh_config, place="NewPlace", lat=45.1, longitude=9.2)

    new_text = read_config_file(config_file_canonical(tmp_home))
    assert "place = NewPlace" in new_text
    assert "latitude = 45.1" in new_text
    assert "longitude = 9.2" in new_text


def test_change_obs_altitude_updates_file(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(altitude="0.0"),
    )

    cfg.change_obs_altitude(fresh_config, alt=123)

    new_text = read_config_file(config_file_canonical(tmp_home))
    assert "altitude = 123" in new_text


def test_change_mpc_code_updates_file(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(mpc_code="500"),
    )

    cfg.change_mpc_code(fresh_config, code="C10")

    new_text = read_config_file(config_file_canonical(tmp_home))
    assert "mpc_code = C10" in new_text


@pytest.mark.parametrize(
    ("cos_phi", "sin_phi", "latitude"),
    [
        pytest.param(1.0, 0.0, 0.0, id="equator"),
        pytest.param(0.7, 0.7, 45.0, id="north"),
        pytest.param(0.7, -0.7, -45.0, id="south"),
        pytest.param(0.0, 1.0, 90.0, id="pole"),
    ],
)
def test_get_observatory_coordinates(monkeypatch, cos_phi, sin_phi, latitude):
    lookup = Mock(return_value=(Angle("2h30m"), cos_phi, sin_phi, "Test Observatory"))
    monkeypatch.setattr(cfg.MPC, "get_observatory_location", lookup)

    lon, lat, altitude, name = cfg.get_observatory_coordinates(" C10\n")

    lookup.assert_called_once_with("C10")
    assert lon == pytest.approx(37.5)
    assert lat == pytest.approx(latitude)
    assert altitude == 0.0
    assert name == "Test Observatory"


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("00", ValueError("invalid code length")),
        ("ZZZ", LookupError("unknown observatory")),
        ("C10", RequestsConnectionError("offline")),
    ],
)
def test_get_observatory_coordinates_propagates_errors(monkeypatch, code, error):
    lookup = Mock(side_effect=error)
    monkeypatch.setattr(cfg.MPC, "get_observatory_location", lookup)

    with pytest.raises(type(error)) as exc_info:
        cfg.get_observatory_coordinates(code)

    assert exc_info.value is error


def test_change_obs_name_updates_file(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home), create_minimal_config_text(obs_name="")
    )

    cfg.change_obs_name(fresh_config, name="AstroObs")

    new_text = read_config_file(config_file_canonical(tmp_home))
    assert "obs_name = AstroObs" in new_text


def test_change_observer_name_updates_file(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(observer_name=""),
    )

    cfg.change_observer_name(fresh_config, name="Jane Doe")

    new_text = read_config_file(config_file_canonical(tmp_home))
    assert "observer_name = Jane Doe" in new_text


def test_virtual_horizon_configuration_writes_values(tmp_home, fresh_config):
    write_config_file(config_file_canonical(tmp_home), create_minimal_config_text())

    horizon = {"nord": "10", "south": "12", "east": "8", "west": "9"}
    cfg.virtual_horizon_configuration(fresh_config, horizon)

    new_text = read_config_file(config_file_canonical(tmp_home))
    assert "nord_altitude = 10" in new_text
    assert "south_altitude = 12" in new_text
    assert "east_altitude = 8" in new_text
    assert "west_altitude = 9" in new_text


@pytest.mark.parametrize("missing", ["nord", "east", "south", "west"])
def test_virtual_horizon_configuration_missing_key_raises(
    tmp_home, fresh_config, missing
):
    write_config_file(config_file_canonical(tmp_home), create_minimal_config_text())
    horizon = {"nord": "1", "east": "1", "south": "1", "west": "1"}
    del horizon[missing]

    with pytest.raises(KeyError, match=f"missing: {missing}"):
        cfg.virtual_horizon_configuration(fresh_config, horizon)


def test_print_obs_config_redacts_sensitive_by_default(tmp_home, fresh_config, capsys):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(
            place="City",
            latitude="45.0",
            longitude="9.0",
            altitude="100.0",
            obs_name="MainObs",
            observer_name="John",
            mpc_code="A12",
        ),
    )

    cfg.print_obs_config(fresh_config)

    stdout = capsys.readouterr().out
    assert "Locality: City" in stdout
    assert "Latitude: ***REDACTED***" in stdout
    assert "Longitude: ***REDACTED***" in stdout
    assert "Altitude: ***REDACTED***" in stdout
    assert "Observer name: John" in stdout
    assert "Observatory name: MainObs" in stdout
    assert "MPC code: A12" in stdout


def test_print_obs_config_shows_values_when_show_sensitive_true(
    tmp_home, fresh_config, capsys
):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(
            place="City",
            latitude="45.0",
            longitude="9.0",
            altitude="100.0",
            obs_name="MainObs",
            observer_name="John",
            mpc_code="A12",
        ),
    )

    cfg.print_obs_config(fresh_config, show_sensitive=True)

    stdout = capsys.readouterr().out
    assert "Locality: City" in stdout
    assert "Latitude: 45.0" in stdout
    assert "Longitude: 9.0" in stdout
    assert "Altitude: 100.0" in stdout
    assert "Observer name: John" in stdout
    assert "Observatory name: MainObs" in stdout
    assert "MPC code: A12" in stdout


def test_print_obs_config_accepts_translated_labels(tmp_home, fresh_config, capsys):
    write_config_file(
        config_file_canonical(tmp_home), create_minimal_config_text(place="City")
    )

    cfg.print_obs_config(
        fresh_config,
        show_sensitive=True,
        labels={"place": "Località", "latitude": "Lat"},
    )

    stdout = capsys.readouterr().out
    assert "Località: City" in stdout
    assert "Lat: 0.0" in stdout
    # Options missing from *labels* keep the msgid-style default.
    assert "Observatory name: " in stdout


def test_print_obs_config_accepts_positional_show_sensitive(
    tmp_home, fresh_config, capsys
):
    """``show_sensitive`` stayed positional-or-keyword for existing callers."""
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(latitude="45.0"),
    )

    cfg.print_obs_config(fresh_config, True)

    assert "Latitude: 45.0" in capsys.readouterr().out


def test_observatory_summary_lines_shows_sensitive_by_default(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(
            place="City", latitude="45.0", longitude="9.0", altitude="100.0"
        ),
    )

    lines = cfg.observatory_summary_lines(fresh_config)

    assert "Latitude: 45.0" in lines
    assert "Longitude: 9.0" in lines
    assert "Altitude: 100.0" in lines


def test_observatory_summary_lines_redacts_when_not_show_sensitive(
    tmp_home, fresh_config
):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(
            place="City", latitude="45.0", longitude="9.0", altitude="100.0"
        ),
    )

    lines = cfg.observatory_summary_lines(fresh_config, show_sensitive=False)

    assert "Locality: City" in lines
    assert "Latitude: ***REDACTED***" in lines
    assert "Longitude: ***REDACTED***" in lines
    assert "Altitude: ***REDACTED***" in lines


def test_observatory_summary_lines_field_order_and_labels(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(
            place="City", latitude="45.0", obs_name="MainObs", mpc_code="A12"
        ),
    )

    lines = cfg.observatory_summary_lines(fresh_config)

    assert [line.split(":", 1)[0] for line in lines] == [
        default_label
        for _option, default_label, _sensitive in cfg.OBSERVATORY_FIELD_LABELS
    ]


def test_observatory_summary_lines_uses_supplied_labels(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(
            place="City", latitude="45.0", obs_name="MainObs", mpc_code="A12"
        ),
    )

    lines = cfg.observatory_summary_lines(
        fresh_config,
        labels={
            "place": "Località",
            "latitude": "Latitudine",
            "obs_name": "Nome Osservatorio",
            "mpc_code": "Codice MPC",
        },
    )

    assert "Località: City" in lines
    assert "Latitudine: 45.0" in lines
    assert "Nome Osservatorio: MainObs" in lines
    assert "Codice MPC: A12" in lines
    # Options missing from *labels* keep the msgid-style default.
    assert "Observer name: " in lines


def test_observatory_summary_lines_fills_missing_observatory_defaults(
    tmp_home, fresh_config
):
    """A config file without ``[Observatory]`` still yields the default summary."""
    write_config_file(config_file_canonical(tmp_home), "[General]\nlang = en\n")

    lines = cfg.observatory_summary_lines(fresh_config, show_sensitive=False)

    assert "Locality: " in lines
    assert f"Latitude: {cfg.REDACTED_PLACEHOLDER}" in lines


def test_tui_observatory_summary_renders_coordinates(tmp_home, fresh_config):
    """The Observatory screen shows the real values, not the redacted log dump."""
    pytest.importorskip("textual")
    from asteroidpy.interface._tui_screens import _observatory_summary

    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(
            place="City", latitude="45.0", longitude="9.0", altitude="100.0"
        ),
    )

    summary = _observatory_summary(fresh_config)

    assert "45.0" in summary
    assert "9.0" in summary
    assert "100.0" in summary
    assert cfg.REDACTED_PLACEHOLDER not in summary


def test_observatory_labels_follow_the_active_locale(italian_catalog):
    from asteroidpy.interface._intl import observatory_labels

    labels = observatory_labels()

    assert labels["place"] == "Località"
    assert labels["latitude"] == "Latitudine"
    assert labels["mpc_code"] == "Codice MPC"
    # Every field must be covered, otherwise the summary falls back to English.
    assert set(labels) == {
        option for option, _label, _sensitive in cfg.OBSERVATORY_FIELD_LABELS
    }


def test_legacy_dump_localizes_labels_and_keeps_redaction(italian_catalog, capsys):
    """The legacy text menu resolves the labels, and still redacts coordinates."""
    from asteroidpy.interface._intl import observatory_labels

    cfg.print_obs_config(italian_catalog, labels=observatory_labels())

    stdout = capsys.readouterr().out
    assert "Località: " in stdout
    assert f"Latitudine: {cfg.REDACTED_PLACEHOLDER}" in stdout
    assert "Codice MPC: 500" in stdout


def test_tui_observatory_summary_localizes_labels(italian_catalog):
    pytest.importorskip("textual")
    from asteroidpy.interface._tui_screens import _observatory_summary

    summary = _observatory_summary(italian_catalog)

    assert "Latitudine: 0.0" in summary
    assert "Codice MPC: 500" in summary


def test_load_config_reads_existing_file(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(lang="en"),
    )

    cfg.load_config(fresh_config)
    assert fresh_config.get("General", "lang") == "en"


def test_load_config_merges_missing_defaults(tmp_home, fresh_config):
    write_config_file(
        config_file_canonical(tmp_home),
        create_minimal_config_text(),
    )
    cfg.load_config(fresh_config)
    assert fresh_config.get("Observatory", "nord_altitude") == "0"


def test_load_config_migrates_legacy_to_canonical(tmp_home, fresh_config):
    leg = config_file_legacy(tmp_home)
    write_config_file(leg, create_minimal_config_text(lang="it"))

    canon = config_file_canonical(tmp_home)
    assert not os.path.exists(canon)

    cfg.load_config(fresh_config)

    assert fresh_config.get("General", "lang") == "it"
    assert os.path.exists(canon)
    merged = read_config_file(canon)
    assert "[General]" in merged and "lang = it" in merged


def test_load_config_initializes_when_missing(tmp_home, fresh_config, monkeypatch):
    initialize = Mock(wraps=cfg.initialize)
    monkeypatch.setattr(cfg, "initialize", initialize)

    cfg.load_config(fresh_config)

    initialize.assert_called_once_with(fresh_config)
    assert os.path.exists(config_file_canonical(tmp_home))


@pytest.mark.parametrize(
    "contents",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"not an INI file\nkey = value\n", id="corrupted"),
        pytest.param(b"[Extra]\nkey = value\nbroken line\n", id="partially-parsed"),
        pytest.param(b"[General]\nlang = \xff\n", id="invalid-utf8"),
        pytest.param(None, id="unreadable"),
    ],
)
def test_load_config_replaces_unusable_file(
    tmp_home, fresh_config, monkeypatch, contents
):
    path = Path(config_file_canonical(tmp_home))
    path.parent.mkdir(parents=True)
    if contents is None:
        path.write_text("[General]\nlang = it\n", encoding="utf-8")
        monkeypatch.setattr(fresh_config, "read", Mock(side_effect=PermissionError))
    else:
        path.write_bytes(contents)

    cfg.load_config(fresh_config)

    expected = ConfigParser()
    expected.read_dict(cfg.SECTION_DEFAULTS)
    assert fresh_config == expected
    persisted = ConfigParser()
    persisted.read(path, encoding="utf-8")
    assert persisted == expected


def test_change_planner_weights_persists_the_planner_section(tmp_home, fresh_config):
    write_config_file(config_file_canonical(tmp_home), create_minimal_config_text())
    cfg.load_config(fresh_config)

    cfg.change_planner_weights(
        fresh_config,
        12,
        {"cloud": 0.5, "seeing": 0.2, "transparency": 0.1, "moon": 0.2},
    )

    reloaded = ConfigParser()
    cfg.load_config(reloaded)
    assert reloaded.get("Planner", "max_nights") == "12"
    assert reloaded.get("Planner", "w_cloud") == "0.5"
    assert reloaded.get("Planner", "w_seeing") == "0.2"
    assert reloaded.get("Planner", "w_transparency") == "0.1"
    assert reloaded.get("Planner", "w_moon") == "0.2"
    assert "w_cloud = 0.5" in read_config_file(config_file_canonical(tmp_home))


def test_planner_weight_factors_match_the_ini_schema():
    # The editor builds its inputs from this mapping, so it must stay in sync with
    # the options the loader knows about.
    assert cfg.PLANNER_WEIGHT_FACTORS == {
        "cloud": "w_cloud",
        "seeing": "w_seeing",
        "transparency": "w_transparency",
        "moon": "w_moon",
    }
    assert set(cfg.PLANNER_WEIGHT_FACTORS.values()) == set(
        cfg.SECTION_DEFAULTS["Planner"]
    ) - {"max_nights"}
