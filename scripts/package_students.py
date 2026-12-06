"""Build the public teaching checkout and its Windows ZIP from an explicit file list."""
from hashlib import sha256
from pathlib import Path
import shutil
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "student-release"
STAGING = OUTPUT / "repository"
ARCHIVE = OUTPUT / "FrameWorkbench-Students-Windows.zip"

# Each entry is reviewed for publication. Local workspaces, saved sessions,
# credentials and installed npm dependencies live outside this list.
FILES = """
.gitignore .gitattributes README.md THIRD_PARTY_NOTICES.md
Setup-Workbench.cmd Check-CAD.cmd FrameWorkbench.exe OpenParametricFrame.FCMacro
build.py cad_kernel.py dwg_import.py freecad_parametric_cli.py freecad_parametric.py
model_es.py model_mtb.py model_swka.py model_swkb.py catalog_live_geometry.py
drawing_index.json drawing_fingerprints.json
frame_agent_evidence.py frame_point_relations.py frame_agent_plan.py frame_agent_tools.py frame_app.py
frame_assistant.py frame_cad_doctor.py frame_cad_tools.py frame_choice_tools.py
frame_detail_audit.py frame_detail_inventory.py frame_detail_joints.py
frame_detail_joints_cad.py frame_detail_profiles.py frame_drawing_evidence.py
frame_confirmed_dimensions.py frame_source_coverage.py frame_source_contours.py frame_coverage_review.py
frame_source_geometry_review.py frame_workflow_gate.py frame_member_readback.py frame_route_witness.py frame_section_axes.py
frame_projection_compare.py frame_projection_edges.py frame_projection_view.py frame_projection_holes.py frame_projection_aux.py
frame_eye_links.py frame_eye_links_cad.py frame_eye_mounts.py frame_eye_mounts_cad.py
frame_pivot_carriers.py frame_pivot_carriers_cad.py
frame_paired_guides.py frame_paired_guides_cad.py
frame_profile_extrusions.py frame_profile_extrusions_cad.py frame_stepped_guides.py frame_stepped_guides_cad.py
frame_stay_end_sections.py frame_stay_end_audit.py
frame_drawing_apprentice.py frame_plan_extensions.py frame_drawn_tube_sections.py frame_drawn_tube_sections_cad.py
frame_drawing_turns.py frame_drawing_turns_cad.py frame_drawing_drills.py frame_drawing_drills_cad.py
frame_forming_readback.py
frame_drawing_guide.py frame_dsh_catalog.mjs frame_dsh_runtime.py frame_kimi_runtime.py frame_chat_media.py
frame_fittings_cad.py frame_infer_fittings.py frame_infer_sections.py
frame_infer_side.py frame_mcp.py frame_new_kernel.py frame_new_tools.py
frame_provider.py frame_sheet_preview.py frame_tool_schema.py frame_units.py
frame_view.py live_controller.py live_geometry.py live_page.py
desktop/Launcher.cs desktop/ezdxf-1.4.4.zip
examples/classroom-frame.dxf scripts/create_classroom_drawing.py
scripts/package_students.py scripts/setup-harness.ps1
harness/package.json harness/package-lock.json harness/drawing-workflow.md
qa/test_frame_agent_plan.py qa/test_frame_agent_evidence.py qa/test_frame_detail_workflow.py qa/test_frame_detail_audit.py
qa/test_frame_detail_joints.py
qa/test_oda_converter.py qa/test_frame_source_coverage.py qa/test_frame_coverage_review.py
qa/test_frame_confirmed_dimensions.py qa/test_frame_profile_extrusions.py qa/test_frame_stepped_guides.py
qa/test_frame_stay_end_audit.py qa/test_frame_stay_end_sections.py
qa/test_frame_drawing_drills.py qa/test_frame_drawing_turns.py qa/test_frame_drawing_apprentice.py qa/test_frame_drawn_tube_sections.py
qa/agent_plan_roundtrip.py qa/test_profile_submission.py qa/test_frame_agent_resume.py
qa/test_forming_station_readback.py qa/test_plate_forming_pairs.py
qa/test_frame_member_routes.py qa/test_frame_workflow_gate.py qa/test_frame_member_readback.py qa/test_frame_route_witness.py
qa/test_source_round_tube.py
qa/test_scoped_dropout_profile.py qa/test_frame_detail_profiles.py
qa/test_frame_section_axes.py
qa/test_frame_projection_compare.py qa/test_frame_projection_edges.py qa/test_frame_projection_holes.py
qa/test_frame_projection_view.py qa/test_frame_projection_aux.py
qa/test_frame_units.py qa/test_assistant_routes.py
qa/test_frame_eye_links.py qa/test_frame_eye_mounts.py qa/test_frame_pivot_carriers.py qa/test_frame_paired_guides.py
example/*.dwg models/*/*.json models/*/*.png
""".split()


def _expand(pattern):
    """Resolve a release entry: a plain path, or a glob such as ``example/*.dwg``."""
    if not any(ch in pattern for ch in "*?["):
        return [Path(pattern)]
    matched = sorted((p.relative_to(ROOT) for p in ROOT.glob(pattern) if p.is_file()),
                     key=lambda p: p.as_posix())
    if not matched:
        raise SystemExit(f"Release pattern matched nothing: {pattern}")
    return matched


def build():
    paths = set()
    for name in FILES:
        paths.update(_expand(name))
    missing = sorted(str(p) for p in paths if not (ROOT / p).is_file())
    if missing:
        raise SystemExit("Missing release inputs: " + ", ".join(missing))
    STAGING.mkdir(parents=True, exist_ok=True)
    if STAGING.resolve() != STAGING or OUTPUT.resolve() != OUTPUT:
        raise ValueError("The release path must be inside this checkout.")
    extras = [p.relative_to(STAGING) for p in STAGING.rglob("*")
              if ".git" not in p.relative_to(STAGING).parts and p.is_file()
              and p.relative_to(STAGING) not in paths]
    if extras:
        raise ValueError("Unlisted files in the staging tree: " + ", ".join(map(str, extras)))
    with tempfile.TemporaryDirectory(dir=OUTPUT) as temp:
        target = Path(temp) / ARCHIVE.name
        with ZipFile(target, "w", ZIP_DEFLATED, compresslevel=6) as archive:
            for rel in sorted(paths):
                source = ROOT / rel
                member = STAGING / rel
                if source.resolve() != source or member.resolve() != member:
                    raise ValueError(f"Release paths must be regular files inside this checkout: {rel}")
                member.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, member)
                info = ZipInfo(rel.as_posix(), (2000, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, member.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=6)
        with ZipFile(target) as check:
            if check.testzip() is not None or len(check.infolist()) != len(paths):
                raise ValueError("ZIP verification failed.")
        target.replace(ARCHIVE)
    print(f"{ARCHIVE} ({len(paths)} files, SHA-256 {sha256(ARCHIVE.read_bytes()).hexdigest()})")


if __name__ == "__main__":
    build()
