from automation_repository import (
    create_automation_run,
    create_automation_source,
    delete_automation_source,
    get_next_enabled_source,
    list_automation_runs,
    list_automation_sources,
    mark_source_completed,
    update_automation_run,
)


def test_automation_sources_are_queued_and_deduplicated(session):
    first = create_automation_source(
        session,
        source_url="https://www.youtube.com/watch?v=source-1",
        label="Kids source",
    )
    second = create_automation_source(
        session,
        source_url="https://www.youtube.com/watch?v=source-2",
    )

    sources = list_automation_sources(session)
    next_source = get_next_enabled_source(session)

    assert [source.id for source in sources] == [first.id, second.id]
    assert next_source.id == first.id
    assert first.status == "ready"
    assert first.enabled is True

    mark_source_completed(
        session,
        first.id,
        source_video_id="video-1",
        youtube_url="https://www.youtube.com/watch?v=uploaded-1",
    )
    completed = list_automation_sources(session)[0]
    assert completed.status == "completed"
    assert completed.last_source_video_id == "video-1"
    assert completed.last_youtube_url == "https://www.youtube.com/watch?v=uploaded-1"


def test_delete_automation_source_disables_instead_of_removing_history(session):
    source = create_automation_source(
        session,
        source_url="https://www.youtube.com/watch?v=source-1",
    )

    assert delete_automation_source(session, source.id) is True
    disabled = list_automation_sources(session)[0]

    assert disabled.enabled is False
    assert disabled.status == "disabled"
    assert get_next_enabled_source(session) is None


def test_automation_run_lifecycle_records_jobs_and_upload(session):
    source = create_automation_source(
        session,
        source_url="https://www.youtube.com/watch?v=source-1",
    )
    run = create_automation_run(
        session,
        preset="kids-auto",
        source=source,
    )

    updated = update_automation_run(
        session,
        run.id,
        status="completed",
        source_video_id="source-1",
        generation_job_id="generation-job",
        selected_clip_id=42,
        upload_job_id="upload-job",
        youtube_url="https://www.youtube.com/watch?v=uploaded",
        result={"ok": True},
    )

    assert updated.status == "completed"
    assert updated.generation_job_id == "generation-job"
    assert updated.selected_clip_id == 42
    assert updated.result_json == {"ok": True}
    assert list_automation_runs(session)[0].id == run.id
