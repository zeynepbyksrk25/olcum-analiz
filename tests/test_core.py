import os

import numpy as np
import pytest
from asammdf import MDF, Signal

from olcum import core


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))


def test_turkish_csv(tmp_path):
    path = tmp_path / "olcum.csv"
    path.write_bytes("Zaman;Güç;Güç;Not\ns;kW;kW;-\n0;1,5;2;a\n1;2,5;;b\n".encode("cp1254"))
    options = core.guess_options(path)
    assert (options.delimiter, options.decimal, options.encoding) == (";", ",", "cp1254")
    options.unit_row = True
    before = path.read_bytes()
    source = core.CsvSource(path, options, "Zaman")
    assert [(c.name, c.unit) for c in source.channels] == [
        ("Zaman", "s"), ("Güç", "kW"), ("Güç (2)", "kW"), ("Not", "-")]
    x, y = source.read(source.channels[1])
    assert list(x) == [0, 1] and list(y) == [1.5, 2.5]
    assert np.isnan(source.read(source.channels[2])[1][1])
    with pytest.raises(ValueError, match="sayısal"):
        source.read(source.channels[3])
    assert path.read_bytes() == before


def test_broken_csv_leaves_no_cache(tmp_path):
    path = tmp_path / "bozuk.csv"
    path.write_text("a;b\n1;2\n3\n")
    with pytest.raises(Exception, match="Expected 2 columns"):
        core.CsvSource(path, core.CsvOptions())
    assert not [p for p in core.cache_dir().glob("*") if os.path.isfile(p)]


def test_large_csv_spans_several_blocks(tmp_path):
    path = tmp_path / "big.csv"
    rows = 3_000_000  # >32 MB; ilk parça tam sayı, sonu ondalık
    with open(path, "w") as f:
        f.write("t;v\n")
        f.writelines(f"{i};{i % 100}\n" for i in range(rows))
        f.write(f"{rows};0,5\n")
    source = core.CsvSource(path, core.CsvOptions(), "t")
    x, y = source.read(source.channels[1])
    assert len(x) == rows + 1 and y[-1] == 0.5


@pytest.mark.parametrize("version,name", [("3.30", "a.mdf"), ("4.10", "a.mf4")])
def test_mdf(tmp_path, version, name):
    mdf = MDF(version=version)
    t = np.arange(5) * 0.1
    mdf.append([Signal(np.arange(5) * 10.0, t, name="rpm", unit="1/min")])
    mdf.append([Signal(np.arange(3.0), t[:3], name="tork", unit="Nm")])
    path = mdf.save(tmp_path / name)
    mdf.close()
    source = core.MdfSource(path)
    assert [(c.name, c.unit) for c in source.channels] == [("rpm", "1/min"), ("tork", "Nm")]
    x, y = source.read(source.channels[1])
    assert np.allclose(x, t[:3]) and list(y) == [0, 1, 2]
    source.close()
