# VibeMetaHumans build common-folder tests. Headless, in any host project with this plugin enabled:
#   UnrealEditor.exe <host>.uproject -ExecCmds="py <this file>" -unattended -RenderOffscreen -nosplash -nosound -NoLiveCoding
# Builds a blank-template character (with the engine's archetype face rig, so no sign-in) with and without a
# common folder and checks where each build's meshes find their skeletons, that refused folders build nothing, that a
# conflicting common folder reports BUILD_FAILED, and that /Game/MetaHumans/Common does not change.
# Writes Saved/VibeMetaHumans/tests/build_common_folder.json (one entry per check: ok + details) and quits the editor.
# Everything goes under a new /Game/VmhTest/CommonFolder_<random> folder, which the test deletes when it ends
# (create_character saves the character asset).
import json
import os
import time
import traceback
import uuid

import unreal

mh, obj, EAL = unreal.MetaHumanCharacterService, unreal.MetaHumanObjectService, unreal.EditorAssetLibrary
TEST = f"/Game/VmhTest/CommonFolder_{uuid.uuid4().hex}"
NAME = "MH_CommonFolder"
DEFAULT_COMMON = "/Game/MetaHumans/Common"
PLUGIN_ROOT = "/MetaHumanCharacter/"
DNA = os.path.join(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_plugins_dir()),
                   "MetaHuman/MetaHumanCoreTechLib/Content/ArchetypeDNA/SKM_Face.dna")
OUT = os.path.join(unreal.Paths.project_saved_dir(), "VibeMetaHumans", "tests")
os.makedirs(OUT, exist_ok=True)
results = {}
character = ""
owned = False  # set once this run has created TEST; only then is it deleted


def check(name, ok, details=None):
    results[name] = {"ok": bool(ok), "details": details}


def assets(folder):
    return sorted(EAL.list_assets(folder, recursive=True, include_folder=False)) if EAL.does_directory_exist(folder) else []


def mesh_skeletons(output_folder):
    """{mesh name: skeleton package or None} for the skeletal meshes in the character's own output folder."""
    found = {}
    for path in assets(output_folder):
        asset = EAL.load_asset(path)
        if isinstance(asset, unreal.SkeletalMesh):
            skeleton = asset.skeleton
            found[path.split(".")[0].rsplit("/", 1)[-1]] = skeleton.get_path_name().split(".")[0] if skeleton else None
    return found


def skeletons_under(skeletons, prefix):
    """The body and face meshes exist and every mesh's skeleton is under prefix."""
    names = list(skeletons)
    return (any(n.endswith("_BodyMesh") for n in names) and any(n.endswith("_FaceMesh") for n in names) and
            all(v is not None and v.startswith(prefix) for v in skeletons.values()))


def call(fn, *args, **kwargs):
    """The parsed result, or {"exception": ...}: an exception would discard a build's result, and a plugin without
    the common_folder_path argument raises TypeError (a failed check, not a crashed test)."""
    try:
        return json.loads(fn(*args, **kwargs))
    except (RuntimeError, TypeError) as e:
        return {"exception": f"{type(e).__name__}: {str(e)[:400]}"}


def status():
    return call(mh.get_build_status, character).get("status")


def messages(result):
    """The build's script messages if they are a non-empty list of strings, else None."""
    m = result.get("script_messages")
    return m if isinstance(m, list) and m and all(isinstance(x, str) for x in m) else None


def plant_conflict(common):
    """An asset of the wrong class where the build copies the face skeleton: the engine's copy-conflict case."""
    return unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        "Face_Archetype_Skeleton", common + "/Face", unreal.MaterialFunction, unreal.MaterialFunctionFactoryNew())


def names_conflict(result):
    text = json.dumps(result.get("build_errors"))
    return "Face_Archetype_Skeleton" in text and "MaterialFunction" in text


def built(result, build_path, common):
    """A successful build of this character into build_path that names the common folder it used."""
    return (result.get("success") is True and result.get("common_folder") == common and
            result.get("blueprints") == [f"{build_path}/{NAME}/BP_{NAME}.BP_{NAME}"])


def finish():
    try:
        if character:
            mh.end_edit(character)
    except Exception:
        pass
    try:
        if owned and EAL.does_directory_exist(TEST) and not EAL.delete_directory(TEST):
            check("cleanup", False, f"could not delete {TEST}")
    except Exception:
        check("cleanup", False, traceback.format_exc()[-600:])
    path = os.path.join(OUT, "build_common_folder.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    failed = [k for k, v in results.items() if not v["ok"]]
    unreal.log(f"build_common_folder: {len(results) - len(failed)} ok, {len(failed)} failed {failed} -> {path}")
    unreal.SystemLibrary.quit_editor()


try:
    if EAL.does_directory_exist(TEST):
        raise RuntimeError(f"{TEST} already exists; not touching it")
    owned = True
    character = json.loads(mh.create_character(TEST, NAME, ""))["character"]
    subsystem = unreal.get_editor_subsystem(unreal.MetaHumanCharacterEditorSubsystem)
    call(mh.end_edit, character)  # refusals are checked on a character that is not open for editing
    common_before = assets(DEFAULT_COMMON)

    # Refused folders: nothing is built, queued or opened for editing.
    refused = {
        "not a content path": "NoMount/Common",
        "unmounted root": "/NoSuchMount/Common",
        "engine content": "/Engine/VmhCommon",
        "engine plugin content": PLUGIN_ROOT + "VmhCommon",
        "the output folder": f"{TEST}/Bad/{NAME}",
        "inside the output folder": f"{TEST}/Bad/{NAME}/Common",
        "a folder containing the output folder": f"{TEST}/Bad",
        "a folder over 160 characters": TEST + "/" + "x" * 160,
    }
    for fn_name, fn in (("build", mh.build), ("build_async", mh.build_async)):
        for why, folder in refused.items():
            r = call(fn, character, "Cinematic", "Cinematic", TEST + "/Bad", "", False, folder)
            check(f"{fn_name} refuses {why}", r.get("success") is False and r.get("error_code") == "BAD_COMMON_FOLDER", r)
        for why, build_path in (("without a build path", ""), ("with a build path outside /Game", "/NoSuchMount/Out"),
                                ("with /Game itself as the build path", "/Game")):
            r = call(fn, character, "Cinematic", "Cinematic", build_path, "", False, TEST + "/BadCommon")
            check(f"{fn_name} refuses a common folder {why}", r.get("success") is False and
                  r.get("error_code") == "BAD_COMMON_FOLDER", r)
        r = call(fn, character, "UEFN", "High", TEST + "/Bad", "", False, TEST + "/BadCommon")
        check(f"{fn_name} refuses a common folder for UEFN", r.get("success") is False and
              r.get("error_code") == "BAD_COMMON_FOLDER", r)
    check("refusals build nothing", assets(TEST + "/Bad") == [] and assets(TEST + "/BadCommon") == [],
          assets(TEST + "/Bad") + assets(TEST + "/BadCommon"))
    check("refusals queue nothing", status() == "not_requested", status())
    check("refusals leave the character closed for editing",
          not subsystem.is_object_added_for_editing(EAL.load_asset(character)), None)

    mh.begin_edit(character)
    rig = json.loads(mh.import_from_face_dna(character, DNA, True, False))
    obj.set_properties(character, '{"bHasHighResolutionTextures": true}')
    can = json.loads(mh.can_build(character))
    check("character can build", can.get("can_build") is True, {"can_build": can, "rig": rig})

    # A build with its own common folder.
    own = call(mh.build, character, "Cinematic", "Cinematic", TEST + "/Own", "", False, TEST + "/Own/Common")
    check("build with a common folder succeeds and names it", built(own, TEST + "/Own", TEST + "/Own/Common"),
          {k: own.get(k) for k in ("success", "exception", "error", "common_folder", "blueprints")})
    check("build with a common folder returns the Control Rig messages as strings",
          own.get("success") is True and messages(own) is not None, own.get("script_messages"))
    skel = mesh_skeletons(f"{TEST}/Own/{NAME}")
    check("build with a common folder uses its skeletons", skeletons_under(skel, TEST + "/Own/Common/"), skel)

    again = call(mh.build, character, "Cinematic", "Cinematic", TEST + "/Own", "", False, TEST + "/Own/Common")
    check("rebuild into the populated common folder succeeds", built(again, TEST + "/Own", TEST + "/Own/Common"),
          {k: again.get(k) for k in ("success", "exception", "error", "build_errors", "blueprints")})
    skel = mesh_skeletons(f"{TEST}/Own/{NAME}")
    check("rebuild still uses the common folder's skeletons", skeletons_under(skel, TEST + "/Own/Common/"), skel)

    # The Optimized pipeline also copies the shared assets into the common folder.
    opt = call(mh.build, character, "Optimized", "High", TEST + "/Opt", "", False, TEST + "/Opt/Common")
    check("Optimized build with a common folder succeeds and names it", built(opt, TEST + "/Opt", TEST + "/Opt/Common"),
          {k: opt.get(k) for k in ("success", "exception", "error", "build_errors", "common_folder", "blueprints")})
    skel = mesh_skeletons(f"{TEST}/Opt/{NAME}")
    check("Optimized build uses its common folder's skeletons", skeletons_under(skel, TEST + "/Opt/Common/"), skel)

    # Calls without a common folder: as before the argument existed.
    old = call(mh.build, character, "Cinematic", "Cinematic", TEST + "/Old", "")
    check("five-argument build builds with no common folder", built(old, TEST + "/Old", "") and
          "script_messages" not in old, {k: old.get(k) for k in ("success", "exception", "common_folder", "blueprints")})
    skel = mesh_skeletons(f"{TEST}/Old/{NAME}")
    check("five-argument build keeps the plugin's skeletons", skeletons_under(skel, PLUGIN_ROOT), skel)
    check("five-argument build creates no common folder", assets(TEST + "/Old/Common") == [], assets(TEST + "/Old/Common"))
    kw = call(mh.build, character, "Cinematic", "Cinematic", TEST + "/Kw", "", False, common_folder_path="")
    check("explicit empty common_folder_path keyword builds with no common folder", built(kw, TEST + "/Kw", ""),
          {k: kw.get(k) for k in ("success", "exception", "common_folder", "blueprints")})
    skel = mesh_skeletons(f"{TEST}/Kw/{NAME}")
    check("explicit empty common_folder_path keeps the plugin's skeletons", skeletons_under(skel, PLUGIN_ROOT), skel)
    check(f"{DEFAULT_COMMON} unchanged by build", assets(DEFAULT_COMMON) == common_before, len(assets(DEFAULT_COMMON)))

    # A common folder holding an incompatible asset where a shared skeleton goes: the engine aborts the copy after
    # it has written the Blueprint.
    blocker = plant_conflict(TEST + "/Conflict/Common")
    conflict = call(mh.build, character, "Cinematic", "Cinematic", TEST + "/Conflict", "", False,
                    TEST + "/Conflict/Common")
    check("conflicting common folder returns BUILD_FAILED with the engine's errors",
          blocker is not None and conflict.get("success") is False and conflict.get("error_code") == "BUILD_FAILED" and
          names_conflict(conflict), {k: conflict.get(k) for k in ("success", "exception", "error_code", "error",
                                                                     "build_errors")})
    again = call(mh.build, character, "Cinematic", "Cinematic", TEST + "/Conflict", "", True, TEST + "/Conflict/Common")
    check("a failed build still runs the requested Blueprint restore", again.get("error_code") == "BUILD_FAILED" and
          isinstance(again.get("preserved"), list) and len(again["preserved"]) == 1 and
          isinstance(again["preserved"][0], dict), {k: again.get(k) for k in ("error_code", "preserved", "exception")})

    # build_async: the folder (given with a trailing slash) reaches the build and its status; then a conflict.
    plant_conflict(TEST + "/AsyncConflict/Common")
    queue = [("Async", TEST + "/Async/Common/"), ("AsyncConflict", TEST + "/AsyncConflict/Common")]
    deadline = time.time() + 1800
    handle = None

    def start_next():
        name, common = queue[0]
        queued = call(mh.build_async, character, "Cinematic", "Cinematic", f"{TEST}/{name}", "", False, common)
        check(f"build_async queues ({name})", queued.get("success") is True, queued)
        return queued.get("success") is True

    def poll(_delta):
        try:
            state = call(mh.get_build_status, character)
            if state.get("status") in ("queued", "running") and "exception" not in state and time.time() < deadline:
                return
            name, _common = queue.pop(0)
            if name == "Async":
                check("build_async finishes and reports its common folder", state.get("status") == "done" and
                      state.get("common_folder") == TEST + "/Async/Common" and
                      state.get("blueprints") == [f"{TEST}/Async/{NAME}/BP_{NAME}.BP_{NAME}"], state)
                check("build_async returns the Control Rig messages", messages(state) is not None,
                      state.get("script_messages"))
                skel_async = mesh_skeletons(f"{TEST}/Async/{NAME}")
                check("build_async uses its common folder's skeletons",
                      skeletons_under(skel_async, TEST + "/Async/Common/"), skel_async)
                check(f"{DEFAULT_COMMON} unchanged by build_async", assets(DEFAULT_COMMON) == common_before,
                      len(assets(DEFAULT_COMMON)))
            else:
                check("build_async on a conflicting common folder fails with BUILD_FAILED",
                      state.get("status") == "failed" and state.get("error_code") == "BUILD_FAILED" and
                      names_conflict(state), state)
            if queue and start_next():
                return
        except Exception:
            check("async checks ran", False, traceback.format_exc()[-800:])
        unreal.unregister_slate_post_tick_callback(handle)
        finish()

    if start_next():
        handle = unreal.register_slate_post_tick_callback(poll)
    else:
        finish()
except Exception:
    check("test ran", False, traceback.format_exc()[-1500:])
    finish()
