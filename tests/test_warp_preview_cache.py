from processing_controller import ProcessingController


def _stroke(index):
    return {
        "x0": float(index),
        "y0": float(index + 1),
        "x1": float(index + 2),
        "y1": float(index + 3),
        "radius": 80.0,
        "strength": 0.55,
    }


def _controller():
    controller = ProcessingController.__new__(ProcessingController)
    controller._warp_proxy_stroke_cache = {}
    return controller


def test_cached_warp_scaling_matches_reference_for_large_history():
    controller = _controller()
    source = [_stroke(i) for i in range(5000)]
    warp = {
        "strokes": source,
        "protection": [{"x": 20.0, "y": 30.0, "radius": 40.0}],
    }

    actual = controller._scale_interactive_recipe_cached(
        "layer-a", warp, None, 0.5, 0.5
    )
    expected = ProcessingController._scale_interactive_recipe(
        warp, None, 0.5, 0.5
    )

    assert actual == expected


def test_cached_warp_scaling_appends_only_new_segment_and_keeps_exact_result():
    controller = _controller()
    source = [_stroke(i) for i in range(100)]
    warp = {"strokes": source, "protection": []}

    first = controller._scale_interactive_recipe_cached(
        "layer-a", warp, None, 0.5, 0.5
    )
    cached_prefix = controller._warp_proxy_stroke_cache[
        ("layer-a", 0.5, 0.5)
    ][2]

    source.append(_stroke(100))
    second = controller._scale_interactive_recipe_cached(
        "layer-a", warp, None, 0.5, 0.5
    )

    assert second["warp"]["strokes"][:-1] == first["warp"]["strokes"]
    assert controller._warp_proxy_stroke_cache[
        ("layer-a", 0.5, 0.5)
    ][2] is cached_prefix
    assert second == ProcessingController._scale_interactive_recipe(
        warp, None, 0.5, 0.5
    )


def test_cached_warp_scaling_rebuilds_after_source_list_replacement():
    controller = _controller()
    first_source = [_stroke(1), _stroke(2)]
    controller._scale_interactive_recipe_cached(
        "layer-a", {"strokes": first_source, "protection": []}, None, 0.5, 0.5
    )

    replacement = [_stroke(9)]
    actual = controller._scale_interactive_recipe_cached(
        "layer-a", {"strokes": replacement, "protection": []}, None, 0.5, 0.5
    )

    assert actual["warp"]["strokes"][0]["x0"] == 4.5
    assert len(actual["warp"]["strokes"]) == 1


def test_cache_clear_rebuilds_after_history_restores_recipe_in_place():
    controller = _controller()
    source = [_stroke(1)]
    warp = {"strokes": source, "protection": []}
    controller._scale_interactive_recipe_cached("layer-a", warp, None, 0.5, 0.5)

    # Отмена/повтор истории сбрасывает кэш; восстановленный рецепт может
    # использовать тот же список, но содержать другие сегменты.
    controller._warp_proxy_stroke_cache.clear()
    source[:] = [_stroke(7)]
    actual = controller._scale_interactive_recipe_cached(
        "layer-a", warp, None, 0.5, 0.5
    )

    assert actual["warp"]["strokes"][0]["x0"] == 3.5
