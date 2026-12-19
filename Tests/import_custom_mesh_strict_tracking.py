# VibeMetaHumans import_from_custom_mesh tests. Never run in a shared editor: run it only in a disposable editor process
# with GeometryScripting and rendering, from a runner that imports this module, calls run() and keeps the returned
# report (the module writes no report and never quits or closes the editor; executing the file directly refuses).
# Explicit opt-in, all checked before any fixture, tracking or render: the environment variable VMH_TEST_USERDIR_ROOT
# names an absolute, existing, dedicated parent folder for disposable runs (never the project folder or one of its
# parents); the editor was started with -unattended and an explicit -UserDir=<a run folder strictly inside that root>;
# and the project Saved folder resolves strictly inside that UserDir (so never the project's own or a shared Saved).
# Conforms blank-template characters to the engine's own MetaHuman template meshes (SKM_Body with SKM_Face as the head,
# which the tracker finds a face on) and to SKM_Body with a featureless sphere as the head (no face to find). Checks
# that the default call still solves after a failed tracking (with its warning), that require_face_tracking=True
# refuses track_face=False before touching the character, stops on a failed tracking before the solve with the
# tracking evidence and an unchanged character, and solves with real curves and points when the face is found.
# No sign-in, no optional content. Everything goes under a new /Game/VmhTest/FaceTrackStrict_<id> folder, which the
# test deletes when it ends (create_character saves the character asset). The face renders go to
# <Saved>/VibeMetaHumans/FaceTrack_<mesh>.png: the test refuses when either render path exists (a dangling link
# counts), and deletes only the renders it found absent and this run wrote, never an existing file.
import json
import math
import os
import re
import struct
import time
import traceback
import uuid

import unreal

mh, obj, EAL = unreal.MetaHumanCharacterService, unreal.MetaHumanObjectService, unreal.EditorAssetLibrary
BODY = "/MetaHumanCharacter/Body/IdentityTemplate/SKM_Body"
FACE = "/MetaHumanCharacter/Face/SKM_Face"
SIZE = 512  # tracking image size
TOL = 0.01  # cm, state comparisons
SAVED = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())
RENDERS = os.path.join(SAVED, "VibeMetaHumans")
OPT_IN = "VMH_TEST_USERDIR_ROOT"
HEAD_NAME = "SM_FeaturelessHead"


def render_file(renders, mesh_name):
    """Where TrackFaceOnMesh writes a mesh's face render (Saved/VibeMetaHumans/FaceTrack_<mesh name>.png)."""
    return os.path.join(renders, "FaceTrack_%s.png" % mesh_name)


def _real(path):
    return os.path.normcase(os.path.realpath(path))


def _inside(child, parent):
    """child strictly inside parent (both already resolved)."""
    return child != parent and os.path.commonpath([child, parent]) == parent


def run_isolation(saved, project_dir, command_line, env):
    """The run's UserDir when this process opted in to a disposable run, else ValueError (see the header)."""
    root = env.get(OPT_IN, "")
    if not root or not os.path.isabs(root) or not os.path.isdir(root):
        raise ValueError(f"refusing: {OPT_IN} must name an existing absolute dedicated runs folder (got {root!r})")
    root = _real(root)
    project = _real(project_dir)
    if root == project or _inside(project, root):
        raise ValueError(f"refusing: {OPT_IN} {root} is the project folder or contains it")
    if not re.search(r'(?i)(?:^|\s)-unattended(?=\s|$)', command_line):
        raise ValueError("refusing: the editor was not started with -unattended")
    m = re.search(r'(?i)(?:^|\s)-UserDir=(?:"([^"]+)"|(\S+))', command_line)
    if not m:
        raise ValueError("refusing: the editor was not started with an explicit -UserDir=")
    userdir = _real(m.group(1) or m.group(2))
    if not _inside(userdir, root):
        raise ValueError(f"refusing: -UserDir {userdir} is not inside {OPT_IN} {root}")
    if not _inside(_real(saved), userdir):
        raise ValueError(f"refusing: Saved {saved} is not inside the run's UserDir {userdir}")
    return userdir


def render_preflight(saved, renders, mesh_names, project_dir, command_line, env):
    """The render paths this run will write, or ValueError before anything runs: the process opted in to a disposable
    run (run_isolation), and no render path may exist (os.path.lexists: a dangling link or junction counts)."""
    run_isolation(saved, project_dir, command_line, env)
    paths = [render_file(renders, n) for n in mesh_names]
    taken = [p for p in paths if os.path.lexists(p)]
    if taken:
        raise ValueError(f"refusing: face render path(s) already exist and would be overwritten: {taken}")
    return paths


def new_state():
    tag = "%d_%s" % (int(time.time() * 1000), uuid.uuid4().hex[:8])
    return {"test": "/Game/VmhTest/FaceTrackStrict_" + tag, "tag": tag, "results": {}, "not_run": [],
            "owned": False, "characters": [], "renders_before": {}, "t0": time.time()}


S = new_state()


def check(name, ok, details=None):
    S["results"][name] = {"ok": bool(ok), "details": details}


def not_run(*names):
    S["not_run"].extend(names)


def call(fn, *args, **kwargs):
    """The parsed result, or {"exception": ...}: a plugin without require_face_tracking raises TypeError (a failed
    check, not a crashed test)."""
    try:
        return json.loads(fn(*args, **kwargs))
    except (RuntimeError, TypeError, ValueError) as e:
        return {"exception": f"{type(e).__name__}: {str(e)[:400]}"}


def pos(*values):
    """Every value a whole number above 0: counts compared or asserted must not be empty or missing."""
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 and float(v).is_integer()
               for v in values)


def subsystem():
    return unreal.get_editor_subsystem(unreal.MetaHumanCharacterEditorSubsystem)


def load(path):
    return EAL.load_asset(path)


def is_open(path):
    return subsystem().is_object_added_for_editing(load(path))


def create(name, height=None):
    """A fresh blank-template character (closed for editing), optionally given a height so a reset shows."""
    r = call(mh.create_character, S["test"], name, "")
    path = r.get("character")
    if not path:
        raise RuntimeError(f"create_character {name}: {r}")
    S["characters"].append(path)
    if height is not None:
        h = call(mh.set_body_constraints, path, json.dumps({"Height": height}))
        if h.get("success") is not True:
            raise RuntimeError(f"set_body_constraints {name}: {h}")
    return path


def landmarks(path):
    """[[x, y, z], ...] of the character's face landmarks (opens it for editing)."""
    r = call(mh.get_face_landmarks, path)
    pts = r.get("landmarks") or {}
    return [pts[k] for k in sorted(pts, key=int)] if r.get("success") is True else None


def max_delta(a, b):
    if not a or not b or len(a) != len(b):
        return None
    return max(abs(x - y) for p, q in zip(a, b) for x, y in zip(p, q))


def tracking_count(path):
    """Tracking results stored on the character (CommitTargetMeshTrackingResults adds one per target mesh key), or
    None when they cannot be read (then every check on them fails)."""
    try:
        coll = load(path).get_editor_property("target_mesh_tracking_results_collection")
        return len(coll.get_editor_property("per_mesh_tracking_results"))
    except Exception:
        return None


def same_state(path, ref):
    """(face equal, body equal) between two open characters: the subsystem evaluates both states' vertices."""
    sub = subsystem()
    return (sub.compare_face_state(load(path), load(ref), TOL), sub.compare_body_state(load(path), load(ref), TOL))


def png_size(path):
    """(width, height) from the PNG header, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", head[16:24])


def render_of(result):
    """The face render the call reports, if it is a PNG of the requested size written by this run."""
    track = result.get("face_tracking") if isinstance(result.get("face_tracking"), dict) else {}
    path = track.get("render")
    if not path or result.get("face_render") != path or not os.path.isfile(path):
        return None
    if os.path.getmtime(path) < S["t0"] - 1 or png_size(path) != (SIZE, SIZE):
        return None
    return path


def render_path(mesh):
    return render_file(RENDERS, mesh.rsplit("/", 1)[-1].split(".")[0])


def vec(text, keys):
    """Floats keyed X/Y/Z (FVector::ToString) or P/Y/R (FRotator::ToString), or None."""
    if not isinstance(text, str):
        return None
    got = dict(re.findall(r"([A-Z])=(-?[0-9.]+)", text))
    try:
        return [float(got[k]) for k in keys]
    except (KeyError, ValueError):
        return None


def camera_oracle(track, centre, radius):
    """(ok, details): the reported camera against the sphere head built by the test. Independent expectations: the
    head centre and size from the sphere's construction (size = |extent| = r*sqrt(3), a lat-long sphere's polygon
    extent no more than 2% short), and the tool's framing from the engine source: 1.8 head sizes along +Y, raised
    0.2 sizes, looking at the centre, FOV 2*atan(size/(2*1.8 size)) = 31.1 deg clamped to [35, 110], SIZE pixels."""
    hc, cam = vec(track.get("head_center_cm"), "XYZ"), vec(track.get("camera_cm"), "XYZ")
    rot, size = vec(track.get("camera_rotation"), "PYR"), track.get("head_size_cm")
    d = {"head_center": hc, "head_size": size, "camera": cam, "rotation": rot, "fov": track.get("fov_deg"),
         "image_size": track.get("image_size"), "sphere_centre": centre, "sphere_radius": radius}
    if None in (hc, cam, rot) or not isinstance(size, (int, float)) or not math.isfinite(size):
        return False, d
    want = radius * math.sqrt(3)
    exp_cam = [centre[0], centre[1] + 1.8 * size, centre[2] + 0.2 * size]
    exp_pitch = math.degrees(math.atan2(-0.2, 1.8))
    d.update(expected_size=[0.98 * want, 1.001 * want], expected_camera=exp_cam, expected_pitch=exp_pitch)
    ok = (max(abs(a - b) for a, b in zip(hc, centre)) <= 0.05 and 0.98 * want <= size <= 1.001 * want and
          max(abs(a - b) for a, b in zip(cam, exp_cam)) <= 0.05 and abs(rot[0] - exp_pitch) <= 0.01 and
          abs(rot[1] + 90) <= 0.01 and abs(rot[2]) <= 0.01 and track.get("fov_deg") == 35 and
          track.get("image_size") == SIZE)
    return ok, d


def tracked(result):
    t = result.get("face_tracking") if isinstance(result.get("face_tracking"), dict) else {}
    return t.get("curves"), t.get("points")


def face_warning(result):
    return [w for w in result.get("warnings") or [] if isinstance(w, str) and w.startswith("face tracking failed")]


def make_sphere_head():
    """A featureless, non-Nanite static mesh sphere where SKM_Face's head is: no face for the tracker to find.
    Needs the engine's GeometryScripting plugin in the host."""
    if not hasattr(unreal, "GeometryScript_NewAssetUtils"):
        check("fixture: featureless sphere head", False, "the host needs the GeometryScripting plugin enabled")
        raise RuntimeError("GeometryScripting plugin not enabled")
    face = load(FACE)
    bounds = face.get_bounds()
    center, ext = bounds.origin, bounds.box_extent
    radius = min(ext.x, ext.y)
    centre = unreal.Vector(center.x, center.y, center.z + ext.z * 0.35)
    dm = unreal.DynamicMesh()
    unreal.GeometryScript_Primitives.append_sphere_lat_long(
        dm, unreal.GeometryScriptPrimitiveOptions(), unreal.Transform(location=centre), radius, 24, 32)
    options = unreal.GeometryScriptCreateNewStaticMeshAssetOptions()
    options.enable_nanite = False
    options.enable_collision = False
    mesh, outcome = unreal.GeometryScript_NewAssetUtils.create_new_static_mesh_asset_from_mesh(
        dm, S["test"] + "/" + HEAD_NAME, options)
    ok = mesh is not None and outcome == unreal.GeometryScriptOutcomePins.SUCCESS
    details = {"center": [centre.x, centre.y, centre.z], "radius": radius, "outcome": str(outcome),
               "nanite": None if mesh is None else mesh.get_editor_property("nanite_settings").enabled,
               "vertices": None if mesh is None else mesh.get_num_vertices(0)}
    check("fixture: featureless sphere head", ok and details["nanite"] is False and pos(details["vertices"]), details)
    if not ok:
        raise RuntimeError(f"sphere head: {details}")
    S["sphere"] = (details["center"], radius)
    return mesh.get_path_name()


EXPECTED = [
    "preflight: opted-in disposable run UserDir, no existing face render to overwrite",
    "fixture: engine body template mesh loads",
    "fixture: engine face template mesh loads",
    "fixture: featureless sphere head",
    "fixture: no face render for the sphere head yet",
    "fixture: the refusal's character is closed for editing and saved",
    "require_face_tracking with track_face=False is refused as BAD_ARGS",
    "refusal leaves the character closed, clean and unrendered",
    "engine: default call solves after a failed face tracking, with a warning",
    "engine: the default solve changes the character and commits no tracking (positive control)",
    "require_face_tracking=False solves after a failed face tracking, like the default",
    "strict call on a failed face tracking returns FACE_TRACKING_FAILED with the tracker's reason",
    "strict failure reports the tracking evidence (render, camera, mesh facts)",
    "strict failure reports the actual camera (independent of the service)",
    "strict failure does not solve, reset or commit tracking",
    "engine: the default call tracks the template face and solves",
    "strict call with a found face solves with real curves and points",
    "strict success commits the tracking and changes the character",
    "cleanup",
]


def run():
    """Every check; returns {"results", "not_run", ...}. Never quits the editor. Fails closed: an expected check
    that neither ran nor was listed as not run (an abort skipped it) is recorded as failed."""
    try:
        _run()
    except Exception:
        check("test ran", False, traceback.format_exc()[-1500:])
    finally:
        cleanup()
    for name in EXPECTED:
        if name not in S["results"] and name not in S["not_run"]:
            check(name, False, "did not run (an earlier step aborted the test)")
    failed = sorted(k for k, v in S["results"].items() if not v["ok"])
    return {"test": S["test"], "results": S["results"], "not_run": S["not_run"], "failed": failed,
            "summary": f"{len(S['results']) - len(failed)} ok, {len(failed)} failed, {len(S['not_run'])} not run"}


def _run():
    try:
        paths = render_preflight(SAVED, RENDERS, [HEAD_NAME, FACE.rsplit("/", 1)[-1]],
                                 unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()),
                                 unreal.SystemLibrary.get_command_line(), os.environ)
    except ValueError as e:
        check("preflight: opted-in disposable run UserDir, no existing face render to overwrite", False, str(e))
        raise
    check("preflight: opted-in disposable run UserDir, no existing face render to overwrite", True, paths)
    S["renders_before"] = {p: False for p in paths}  # only these, found absent, may be deleted by cleanup
    if EAL.does_directory_exist(S["test"]):
        raise RuntimeError(f"{S['test']} already exists; not touching it")
    S["owned"] = True
    for name, path in (("body", BODY), ("face", FACE)):
        check(f"fixture: engine {name} template mesh loads", isinstance(load(path), unreal.SkeletalMesh), path)
    head = make_sphere_head()
    check("fixture: no face render for the sphere head yet", render_path(head) in S["renders_before"] and
          not os.path.lexists(render_path(head)), render_path(head))

    # 1. Contradictory flags: refused before the character is opened, rendered or solved.
    refused = create("MH_Refused")
    pkg = load(refused).get_outermost()
    check("fixture: the refusal's character is closed for editing and saved",
          not is_open(refused) and not unreal.EditorLoadingAndSavingUtils.is_package_dirty(pkg),
          {"open": is_open(refused), "dirty": unreal.EditorLoadingAndSavingUtils.is_package_dirty(pkg)})
    r = call(mh.import_from_custom_mesh, refused, BODY, head, True, False, SIZE, True)
    check("require_face_tracking with track_face=False is refused as BAD_ARGS",
          r.get("success") is False and r.get("error_code") == "BAD_ARGS" and
          "bRequireFaceTracking" in (r.get("error") or "") and "bTrackFace" in (r.get("error") or ""), r)
    if "exception" in r:
        not_run("refusal leaves the character closed, clean and unrendered")
    else:
        check("refusal leaves the character closed, clean and unrendered",
              not is_open(refused) and not unreal.EditorLoadingAndSavingUtils.is_package_dirty(pkg) and
              not os.path.isfile(render_path(head)) and "face_tracking" not in r,
              {"open": is_open(refused), "dirty": unreal.EditorLoadingAndSavingUtils.is_package_dirty(pkg),
               "render": os.path.isfile(render_path(head))})

    # A reference character with the same pre-state as the ones conformed below (blank template, 190 cm).
    ref = create("MH_Reference", 190)

    # 2. Default call on a head with no face: tracking fails, the solve still runs and reports success.
    legacy = create("MH_DefaultFails", 190)
    before = same_state(legacy, ref)
    lm0 = landmarks(legacy)
    r = call(mh.import_from_custom_mesh, legacy, BODY, head, True, True, SIZE)
    lm1 = landmarks(legacy)
    after = same_state(legacy, ref)
    curves, points = tracked(r)
    check("engine: default call solves after a failed face tracking, with a warning",
          r.get("success") is True and r.get("solved") is True and len(face_warning(r)) == 1 and
          curves is None and points is None and render_of(r) is not None,
          {k: r.get(k) for k in ("success", "exception", "error", "solved", "warnings", "face_tracking")})
    check("engine: the default solve changes the character and commits no tracking (positive control)",
          before == (True, True) and after != (True, True) and (max_delta(lm0, lm1) or 0) > TOL and
          tracking_count(legacy) == 0,
          {"same_as_reference_before": before, "after": after, "landmark_delta": max_delta(lm0, lm1),
           "landmarks": None if lm0 is None else len(lm0), "tracking": tracking_count(legacy)})
    subsystem().remove_object_to_edit(load(legacy))

    # 3. The same call with require_face_tracking=False given explicitly: identical outcome.
    explicit = create("MH_ExplicitFalse", 190)
    e = call(mh.import_from_custom_mesh, explicit, BODY, head, True, True, SIZE, require_face_tracking=False)
    check("require_face_tracking=False solves after a failed face tracking, like the default",
          e.get("success") is True and e.get("solved") is True and face_warning(e) == face_warning(r) and
          len(face_warning(e)) == 1 and sorted(set(e) - {"seconds"}) == sorted(set(r) - {"seconds"}),
          {k: e.get(k) for k in ("success", "exception", "error", "solved", "warnings")})
    if "exception" not in e:
        subsystem().remove_object_to_edit(load(explicit))

    # 4. Strict call on the same head: stops before the solve with the tracking evidence; character unchanged.
    strict = create("MH_StrictFails", 190)
    before = same_state(strict, ref)
    lm0 = landmarks(strict)
    count0 = tracking_count(strict)
    s = call(mh.import_from_custom_mesh, strict, BODY, head, True, True, SIZE, True)
    msg = s.get("error") or ""
    curves, points = tracked(s)
    check("strict call on a failed face tracking returns FACE_TRACKING_FAILED with the tracker's reason",
          s.get("success") is False and s.get("error_code") == "FACE_TRACKING_FAILED" and
          msg.startswith("face tracking failed (") and "found no face" in msg and s.get("solved") is False and
          msg.endswith("; see face_render") == bool(render_of(s)) and "was not solved and is unchanged" not in msg,
          {k: s.get(k) for k in ("success", "exception", "error_code", "error", "solved")})
    check("strict failure reports the tracking evidence (render, camera, mesh facts)",
          render_of(s) is not None and curves is None and points is None and s.get("character") == strict and
          isinstance(s.get("face_tracking", {}).get("tracked_with"), str) and
          pos(s.get("vertices"), s.get("triangles")) and s.get("parts") == "HeadAndBody" and
          isinstance(s.get("warnings"), list) and face_warning(s) == [] and "seconds" not in s,
          {k: s.get(k) for k in ("character", "mesh", "parts", "vertices", "triangles", "height_cm", "facing",
                                 "face_tracking", "face_render", "warnings", "seconds")})
    cam_ok, cam = camera_oracle(s.get("face_tracking") or {}, *S["sphere"])
    check("strict failure reports the actual camera (independent of the service)", cam_ok, cam)
    if "exception" in s:
        not_run("strict failure does not solve, reset or commit tracking")
    else:
        lm1 = landmarks(strict)
        after = same_state(strict, ref)
        check("strict failure does not solve, reset or commit tracking",
              before == (True, True) and after == (True, True) and lm0 is not None and pos(len(lm0)) and
              max_delta(lm0, lm1) is not None and max_delta(lm0, lm1) <= TOL and count0 == 0 and
              tracking_count(strict) == 0,
              {"same_as_reference_before": before, "after": after, "landmark_delta": max_delta(lm0, lm1),
               "landmarks": None if lm0 is None else len(lm0), "tracking": [count0, tracking_count(strict)]})
    subsystem().remove_object_to_edit(load(strict))

    # 5. Default call on SKM_Face: the tracker finds the face (engine fixture control, also on the base).
    control = create("MH_DefaultTracks")
    c = call(mh.import_from_custom_mesh, control, BODY, FACE, True, True, SIZE)
    curves, points = tracked(c)
    check("engine: the default call tracks the template face and solves",
          c.get("success") is True and c.get("solved") is True and pos(curves, points) and face_warning(c) == [] and
          tracking_count(control) == 1,
          {k: c.get(k) for k in ("success", "exception", "error", "solved", "warnings", "face_tracking")})
    subsystem().remove_object_to_edit(load(control))

    # 6. Strict call on SKM_Face: tracks, commits the tracking and solves with real curves and points.
    good = create("MH_StrictTracks")
    lm0 = landmarks(good)
    g = call(mh.import_from_custom_mesh, good, BODY, FACE, True, True, SIZE, True)
    curves, points = tracked(g)
    check("strict call with a found face solves with real curves and points",
          g.get("success") is True and g.get("solved") is True and pos(curves, points) and
          points >= curves and face_warning(g) == [] and render_of(g) is not None,
          {k: g.get(k) for k in ("success", "exception", "error", "solved", "warnings", "face_tracking")})
    if "exception" in g:
        not_run("strict success commits the tracking and changes the character")
    else:
        lm1 = landmarks(good)
        check("strict success commits the tracking and changes the character",
              tracking_count(good) == 1 and (max_delta(lm0, lm1) or 0) > TOL,
              {"tracking": tracking_count(good), "landmark_delta": max_delta(lm0, lm1)})


def cleanup():
    """Close every character this run made, delete its folder and the face renders it wrote; checked."""
    details = {}
    try:
        sub = subsystem()
        for path in S["characters"]:
            c = EAL.load_asset(path) if EAL.does_asset_exist(path) else None
            if c is not None and sub.is_object_added_for_editing(c):
                sub.remove_object_to_edit(c)
        if S["owned"] and EAL.does_directory_exist(S["test"]):
            details["deleted"] = EAL.delete_directory(S["test"])
        details["folder_left"] = EAL.does_directory_exist(S["test"]) or bool(
            EAL.list_assets(S["test"], recursive=True, include_folder=False)) if S["owned"] else None
        removed, kept = [], []
        for png, existed in S["renders_before"].items():
            if (not existed and os.path.isfile(png) and not os.path.islink(png) and
                    os.path.getmtime(png) >= S["t0"] - 1):
                os.remove(png)
                removed.append(png)
            elif existed:
                kept.append(png)
        details.update(renders_removed=removed, renders_kept_preexisting=kept)
        details["renders_left"] = [p for p, existed in S["renders_before"].items() if not existed and os.path.lexists(p)]
        check("cleanup", not details.get("folder_left") and not details["renders_left"], details)
    except Exception:
        details["error"] = traceback.format_exc()[-800:]
        check("cleanup", False, details)


if __name__ == "__main__":
    # Executed as a file (for example in a shared editor): refuse without running, writing or quitting anything.
    raise RuntimeError("import_custom_mesh_strict_tracking: import this module from a disposable test run and call run()")
