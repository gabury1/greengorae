"""`scripts/mock_hub.py` 의 접속·MAC 옵션 테스트.

모커는 패키지가 아니라 스크립트라 경로로 읽어 들인다. 브로커에 실제로 붙지 않고,
인자 → `aiomqtt.Client` 키워드 변환과 노드 MAC 생성만 본다.
"""

from __future__ import annotations

import argparse
import importlib.util
import ssl
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "mock_hub.py"


@pytest.fixture(scope="module")
def mock_hub():
    spec = importlib.util.spec_from_file_location("mock_hub_under_test", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── 접속 대상 ───────────────────────────────────────────────────────────────


def test_기본은_평문_tcp_localhost_1883이다(mock_hub):
    args = mock_hub._build_parser().parse_args([])

    assert mock_hub._broker_client_kwargs(args) == {"hostname": "localhost", "port": 1883}


def test_broker_host_port_는_예전대로_평문_tcp로_간다(mock_hub):
    args = mock_hub._build_parser().parse_args(["--broker-host", "mosquitto", "--broker-port", "11883"])

    assert mock_hub._broker_client_kwargs(args) == {"hostname": "mosquitto", "port": 11883}


def test_wss_url_은_웹소켓_TLS_443_경로를_그대로_쓴다(mock_hub):
    args = mock_hub._build_parser().parse_args(["--broker-url", "wss://mqtt-dev.greengorae.com/mqtt"])

    kwargs = mock_hub._broker_client_kwargs(args)

    assert kwargs["hostname"] == "mqtt-dev.greengorae.com"
    assert kwargs["port"] == 443
    assert kwargs["transport"] == "websockets"
    assert kwargs["websocket_path"] == "/mqtt"
    assert isinstance(kwargs["tls_context"], ssl.SSLContext)
    # 인증서 검증을 끄지 않는다 — 기본 컨텍스트 그대로.
    assert kwargs["tls_context"].verify_mode == ssl.CERT_REQUIRED


def test_wss_url_에_경로가_없으면_펌웨어와_같은_mqtt_경로를_쓴다(mock_hub):
    args = mock_hub._build_parser().parse_args(["--broker-url", "wss://mqtt-dev.greengorae.com"])

    assert mock_hub._broker_client_kwargs(args)["websocket_path"] == "/mqtt"


def test_ws_url_은_TLS_없이_웹소켓(mock_hub):
    args = mock_hub._build_parser().parse_args(["--broker-url", "ws://localhost:9001/mqtt"])

    kwargs = mock_hub._broker_client_kwargs(args)

    assert kwargs == {
        "hostname": "localhost",
        "port": 9001,
        "transport": "websockets",
        "websocket_path": "/mqtt",
    }


def test_mqtt_url_은_평문_tcp(mock_hub):
    args = mock_hub._build_parser().parse_args(["--broker-url", "mqtt://mosquitto"])

    assert mock_hub._broker_client_kwargs(args) == {"hostname": "mosquitto", "port": 1883}


def test_broker_url_이_host_port_보다_우선한다(mock_hub):
    args = mock_hub._build_parser().parse_args(
        ["--broker-host", "ignored", "--broker-port", "1", "--broker-url", "mqtt://real:2883"]
    )

    assert mock_hub._broker_client_kwargs(args) == {"hostname": "real", "port": 2883}


@pytest.mark.parametrize("url", ["http://x/mqtt", "wss://", "mqtts://x", "x:1883"])
def test_모르는_스킴이나_호스트_없는_url은_거부한다(mock_hub, url, capsys):
    with pytest.raises(SystemExit):
        mock_hub._build_parser().parse_args(["--broker-url", url])


# ── 노드 MAC 앞자리 ─────────────────────────────────────────────────────────


def test_노드_MAC_기본_앞자리는_예전_그대로다(mock_hub):
    args = mock_hub._build_parser().parse_args([])

    assert args.node_mac_prefix == "aa:bb:cc:dd:ee:"
    assert mock_hub._node_macs(mock_hub.SENSOR_MAC_START, 2, args.node_mac_prefix) == [
        "aa:bb:cc:dd:ee:11",
        "aa:bb:cc:dd:ee:13",
    ]


def test_노드_MAC_앞자리를_바꾸면_노드가_겹치지_않는다(mock_hub):
    args = mock_hub._build_parser().parse_args(["--node-mac-prefix", "02:00:00:00:01:"])

    assert mock_hub._node_macs(mock_hub.IR_MAC_START, 1, args.node_mac_prefix) == ["02:00:00:00:01:12"]


def test_노드_MAC_앞자리는_대문자와_끝콜론_생략을_정규화한다(mock_hub):
    args = mock_hub._build_parser().parse_args(["--node-mac-prefix", "02:00:00:00:0A"])

    assert args.node_mac_prefix == "02:00:00:00:0a:"


@pytest.mark.parametrize("prefix", ["aa:bb:cc:dd", "aa:bb:cc:dd:ee:ff:", "zz:bb:cc:dd:ee:", "aabbccddee"])
def test_다섯_옥텟이_아닌_앞자리는_거부한다(mock_hub, prefix):
    with pytest.raises(argparse.ArgumentTypeError):
        mock_hub._node_mac_prefix(prefix)
