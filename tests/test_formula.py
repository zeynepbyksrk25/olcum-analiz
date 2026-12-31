import numpy as np
import pytest

from olcum import core, formula


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "a.csv"
    path.write_text("t;Devir;Tork;Yakit\ns;rpm;Nm;kg/h\n0;3000;100;8\n1;3000;100;8\n2;3000;100;8\n")
    return core.CsvSource(path, core.CsvOptions(unit_row=True), "t")


@pytest.mark.parametrize("template,expected", list(zip(formula.TEMPLATES, [31.41593, 254.6479, 33.1855, 6.28319])))
def test_templates_match_hand_calculation(source, template, expected):
    name, text, unit = template
    channel = core.calculate(source, name, text, unit)
    assert channel.unit == unit
    assert core.read(source, channel)[1][0] == pytest.approx(expected, rel=1e-4)


def test_chained_and_time_functions(source):
    core.calculate(source, "P", "2*pi*[Devir]*[Tork]", "kW")
    energy = core.calculate(source, "E", "integral([P])", "kJ")
    assert core.read(source, energy)[1][-1] == pytest.approx(62.83185, rel=1e-4)
    flag = core.calculate(source, "f", "where(([Tork] > q(50, 'N*m')) & ([P] > q(1, 'kW')), 1, 0)")
    assert list(core.read(source, flag)[1]) == [1, 1, 1]


@pytest.mark.parametrize("text,message", [
    ("[Devir] + [Tork]", "Birim uyuşmuyor"),
    ("[Yok] * 2", "bulunamadı"),
    ("[Devir] *", "Sözdizimi"),
    ("__import__('os').system('x') + [Devir]", "izin verilmeyen"),
    ("[Devir].real", "izin verilmeyen"),
    ("open([Devir])", "izin verilmeyen"),
    ("2*3", "en az bir"),
    ("10**10**10 * [Devir]", "Hesaplanamadı"),
])
def test_rejected(source, text, message):
    with pytest.raises(ValueError, match=message):
        core.calculate(source, "x", text)
    assert len(source.channels) == 4


def test_units_and_alignment():
    assert str(formula.parse_unit("Nm").dimensionality) == str(formula.parse_unit("J").dimensionality)
    t = np.array([0.0, 1.0, 2.0])
    channels = {"a": (t, t, "m", "s"), "b": (np.array([0.0, 2.0]), np.array([0.0, 20.0]), "m", "s")}
    assert list(formula.evaluate("[a] + [b]", channels)[1]) == [0, 11, 22]


def test_channel_map_persists_and_never_overrides_file_unit(tmp_path):
    channel_map = core.ChannelMap(tmp_path / "m.json")
    channel_map.set("n_mot", "alias", "Devir")
    channel_map.set("n_mot", "unit", "rpm")
    reloaded = core.ChannelMap(tmp_path / "m.json")
    assert reloaded.apply(core.Channel("n_mot", "", "n_mot")).unit == "rpm"
    assert reloaded.apply(core.Channel("n_mot", "Hz", "n_mot")).unit == "Hz"
    assert reloaded.apply(core.Channel("n_mot", "", "n_mot")).label == "Devir"


def test_recalculate_after_unit_change(source):
    channel = core.calculate(source, "n2", "[Devir]*2")
    index = source.channels.index(core.find_channel(source, "Devir"))
    source.channels[index] = core.Channel("Devir", "Hz", "Devir")
    assert not core.recalculate(source)
    assert core.find_channel(source, "n2").unit == "Hz"
    source.channels[index] = core.Channel("Devir", "uydurma", "Devir")
    assert "Birim tanınmadı" in core.recalculate(source)[0]
    with pytest.raises(ValueError, match="n2"):
        core.read(source, channel)


def test_corrupt_channel_map_is_kept_aside(tmp_path):
    path = tmp_path / "m.json"
    path.write_text("{bozuk")
    assert core.ChannelMap(path).entries == {}
    assert path.with_suffix(".bozuk").read_text() == "{bozuk"
