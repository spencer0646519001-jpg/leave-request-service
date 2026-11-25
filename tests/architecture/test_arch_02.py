"""ARCH-02: 每個 port 都有 fake adapter。"""

import importlib
import inspect
import pkgutil
from typing import Protocol

import app.ports
from app.adapters.fakes.audit import InMemoryAuditLog
from app.adapters.fakes.clock import FixedClock
from app.adapters.fakes.directory import FakeDirectory
from app.adapters.fakes.holidays import FakeHolidayCalendar
from app.adapters.fakes.identity import FakeIdentity
from app.adapters.fakes.parser import FakeParser
from app.adapters.fakes.repos import InMemoryBalanceRepo, InMemoryRequestRepo

# §3 的 port 表，每個 port 對應一個 fake 的建立方式
FAKE_FACTORIES = {
    "LeaveParser": FakeParser,
    "HolidayCalendar": FakeHolidayCalendar,
    "BalanceRepository": InMemoryBalanceRepo,
    "LeaveRequestRepository": InMemoryRequestRepo,
    "Directory": FakeDirectory,
    "IdentityProvider": FakeIdentity,
    "Clock": FixedClock,
    "AuditLog": InMemoryAuditLog,
}


def discover_ports() -> dict[str, type]:
    ports = {}
    for info in pkgutil.iter_modules(app.ports.__path__):
        module = importlib.import_module(f"app.ports.{info.name}")
        for name, obj in inspect.getmembers(module, inspect.isclass):
            if obj.__module__ == module.__name__ and Protocol in obj.__mro__[1:]:
                ports[name] = obj
    return ports


def protocol_methods(port: type) -> list[str]:
    return [
        name for name, member in vars(port).items() if not name.startswith("_") and callable(member)
    ]


def call_shape(func) -> tuple:
    """呼叫端看得到的簽名：參數名稱、種類（位置／關鍵字）、預設值，以及是否為 async。"""
    params = tuple((p.name, p.kind, p.default) for p in inspect.signature(func).parameters.values())
    return params, inspect.iscoroutinefunction(func)


def test_arch_02_every_port_has_fake():
    ports = discover_ports()

    assert set(ports) == set(FAKE_FACTORIES)
    for name, port in ports.items():
        fake = FAKE_FACTORIES[name]()
        assert isinstance(fake, port), f"{type(fake).__name__} 不符合 {name}"
        for method in protocol_methods(port):
            expected = call_shape(getattr(port, method))
            actual = call_shape(getattr(type(fake), method))
            assert actual == expected, f"{type(fake).__name__}.{method} 簽名與 {name} 不一致"
