def test_greengorae_control_public_api_importable():
    from greengorae_control import (
        ControlDecision,
        ControlInput,
        ControllerConfig,
        ControllerPhase,
        ControllerState,
        decide,
    )

    assert callable(decide)
    # 공개 타입들이 실제로 존재하는지 (이름 오타 가드)
    assert ControlInput.__name__ == "ControlInput"
    assert ControllerState.__name__ == "ControllerState"
    assert ControllerConfig.__name__ == "ControllerConfig"
    assert ControllerPhase.__name__ == "ControllerPhase"
    assert ControlDecision.__name__ == "ControlDecision"
