from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .authorization import claim_authorization, complete_authorization, verify_authorization
from .capabilities import require_capabilities
from .errors import ConfigurationError, ValidationError
from .inventory import audio_stream, probe_media, require_tool
from .mastering import mastering_filter, measure_presentation, plan_true_peak, solve_transition
from .metadata import metadata_args, sidecar_path
from .planning import load_project
from .profiles import load_profile
from .util import sha256_file, utc_now, write_json_atomic
from .validation import inspect_encoder_timing, validate_output


def _ffmpeg(command: list[str]) -> None:
    require_tool("ffmpeg")
    subprocess.run(["ffmpeg","-nostdin","-hide_banner","-v","error","-y",*command],check=True)


def _presentation(profile: dict[str,Any], source: Path) -> tuple[int,int]:
    stream=audio_stream(probe_media(source))
    rate=int(stream["sample_rate"]) if profile.get("sample_rate_hz")=="source" else int(profile["sample_rate_hz"])
    channels=int(stream["channels"]) if profile.get("channels")=="project" else int(profile["channels"])
    return rate,channels


def _section_filter(section: dict[str,Any], rate: int, channels: int, plan: dict[str,Any]) -> str:
    layout="mono" if channels==1 else "stereo"
    return f"atrim=start_sample={section['start_sample']}:end_sample={section['end_sample']},asetpts=PTS-STARTPTS,aresample={rate},aformat=channel_layouts={layout},{mastering_filter(plan)}"


def _plan_single(preflight: dict[str,Any]) -> tuple[dict[str,Any],int,int,dict[str,Any]]:
    profile=preflight["profile"]; section=preflight["sections"][0]; source=Path(section["resolved_path"]); rate,channels=_presentation(profile,source)
    measured=measure_presentation(source,rate,channels,int(section["start_sample"]),int(section["end_sample"]))
    params=preflight["processing_parameters"]
    plan=plan_true_peak(float(measured["true_peak_dbtp"]),float(profile["true_peak_ceiling_dbtp"]),float(params["max_static_reduction_db"]),str(params["limiter_mode"]))
    return plan,rate,channels,measured


def _render_single(preflight: dict[str,Any], project: dict[str,Any], output: Path) -> dict[str,Any]:
    profile=preflight["profile"]; section=preflight["sections"][0]; source=Path(section["resolved_path"])
    plan,rate,channels,measured=_plan_single(preflight)
    args=["-i",str(source)]; artwork=preflight.get("artwork") if profile.get("attach_artwork") else None
    if artwork: args += ["-i",artwork["resolved_path"],"-map","0:a:0","-map","1:v:0","-disposition:v:0","attached_pic"]
    else: args += ["-map","0:a:0"]
    args += ["-af",_section_filter(section,rate,channels,plan),"-c:a",str(profile["codec"])]
    if profile.get("bit_rate_bps"): args += ["-b:a",str(profile["bit_rate_bps"]),"-minrate",str(profile["bit_rate_bps"]),"-maxrate",str(profile["bit_rate_bps"]),"-bufsize",str(profile["bit_rate_bps"]*2)]
    if artwork: args += ["-c:v","png"]
    output_format=next(iter(profile["output_formats"])); args += metadata_args(preflight["canonical_metadata"],output_format)
    if output_format=="mp3": args += ["-id3v2_version","3"]
    args += [str(output)]; _ffmpeg(args)
    return {"input_measurement":measured,"true_peak_plan":plan,"sample_rate_hz":rate,"channels":channels}


def _render_m4b(preflight: dict[str,Any], project: dict[str,Any], output: Path) -> tuple[list[dict[str,Any]],dict[str,Any]]:
    profile=preflight["profile"]; params=preflight["processing_parameters"]; configured={x["id"]:x for x in project["sections"]}; artwork=preflight.get("artwork")
    if not artwork: raise ConfigurationError("M4B Author's Edition requires inventoried artwork")
    measurements={}; roles={}
    for section in preflight["sections"]:
        role=str(configured[section["id"]].get("kind","narration")); roles[section["id"]]=role
        measurements[section["id"]]=measure_presentation(Path(section["resolved_path"]),int(profile["sample_rate_hz"]),int(profile["channels"]),int(section["start_sample"]),int(section["end_sample"]))
    narration=next((measurements[s["id"]] for s in preflight["sections"] if roles[s["id"]]=="narration"),None); music=next((measurements[s["id"]] for s in preflight["sections"] if roles[s["id"]]=="music"),None)
    transition=solve_transition(narration,music,params) if narration and music else None; plans={}
    for section in preflight["sections"]:
        role=roles[section["id"]]; measured=measurements[section["id"]]
        plans[section["id"]]=transition[role] if transition else plan_true_peak(float(measured["true_peak_dbtp"]),float(params[f"{role}_true_peak_ceiling_dbtp"]),float(params["max_static_reduction_db"]),str(params["limiter_mode"]))
    chapters=[]
    with tempfile.TemporaryDirectory(prefix="rook-m4b-",dir=output.parent) as raw:
        work=Path(raw); concat_lines=[]; cursor=0.0
        for index,section in enumerate(preflight["sections"]):
            part=work/f"part-{index:03d}.wav"; filt=_section_filter(section,int(profile["sample_rate_hz"]),int(profile["channels"]),plans[section["id"]])
            _ffmpeg(["-i",section["resolved_path"],"-map","0:a:0","-af",filt,"-c:a","pcm_s24le",str(part)]); concat_lines.append(f"file '{part.name}'")
            gap=float(section["gap_ns"])/1e9; start=cursor; cursor+=float(section["duration_ns"])/1e9
            if gap:
                gap_file=work/f"gap-{index:03d}.wav"; _ffmpeg(["-f","lavfi","-i",f"anullsrc=r={profile['sample_rate_hz']}:cl=stereo","-t",f"{gap:.9f}","-c:a","pcm_s24le",str(gap_file)]); concat_lines.append(f"file '{gap_file.name}'"); cursor+=gap
            chapters.append({"title":configured[section["id"]].get("title",section["id"]),"start_seconds":start,"end_seconds":cursor})
        concat=work/"concat.txt"; concat.write_text("\n".join(concat_lines)+"\n",encoding="utf-8")
        audio=work/"audio.m4a"; _ffmpeg(["-f","concat","-safe","0","-i",str(concat),"-c:a","aac","-b:a",str(profile["bit_rate_bps"]),str(audio)])
        meta=work/"chapters.ffmeta"; lines=[";FFMETADATA1"]
        for chapter in chapters: lines += ["[CHAPTER]","TIMEBASE=1/1000",f"START={round(chapter['start_seconds']*1000)}",f"END={round(chapter['end_seconds']*1000)}",f"title={chapter['title']}"]
        meta.write_text("\n".join(lines)+"\n",encoding="utf-8")
        _ffmpeg(["-i",str(audio),"-i",str(meta),"-i",artwork["resolved_path"],"-map","0:a:0","-map","2:v:0","-map_metadata","1","-map_chapters","1","-c:a","copy","-c:v","png","-disposition:v:0","attached_pic",*metadata_args(preflight["canonical_metadata"],"m4b"),str(output)])
    return chapters,{"input_measurements":measurements,"true_peak_plans":plans,"transition_plan":transition}


def _validated_operations(profile: Any, validation: dict[str,Any]) -> dict[str,bool]:
    checks=validation["checks"]
    mapping={
        "measure": bool(validation.get("measurement")),
        "true_peak_manage": bool(checks.get("true_peak_ceiling",checks.get("decoded_section_true_peaks",False))),
        "resample": bool(checks.get("sample_rate")),
        "mix_channels": bool(checks.get("channels")),
        "encode": bool(checks.get("codec")) and bool(checks.get("bit_rate",True)) and bool(checks.get("cbr_independent_packet_check",True)),
        "metadata": all(value for key,value in checks.items() if key.startswith("metadata_")) and any(key.startswith("metadata_") for key in checks),
        "chapters": bool(checks.get("chapter_count")) and bool(checks.get("chapter_titles")) and bool(checks.get("chapter_timing")),
        "artwork": bool(checks.get("attached_artwork")),
        "concat": bool(checks.get("decoded_duration_with_encoder_padding")),
    }
    return {operation:mapping[operation] for operation in sorted(profile.operations)}


def produce(project_path: Path, profile_id: str, authorization_path: Path, authorization_sha256: str) -> dict[str,Any]:
    project_path=project_path.resolve(strict=True); project=load_project(project_path); profile=load_profile(profile_id); require_capabilities(profile.operations)
    preflight=verify_authorization(project,project_path,profile,authorization_path,authorization_sha256)
    if profile.kind=="m4b" and len(preflight["sections"])>2:
        raise ConfigurationError("Use a guarded V7 plan for full-title M4B assembly")
    if profile.kind!="m4b" and len(preflight["sections"])!=1: raise ConfigurationError("Non-M4B profiles require exactly one section")
    output=Path(preflight["destination"])
    if output.exists(): raise ConfigurationError(f"Refusing to overwrite existing output: {output}")
    state=claim_authorization(preflight)
    try:
        output.parent.mkdir(parents=True,exist_ok=True)
        if profile.kind=="m4b": chapters,execution=_render_m4b(preflight,project,output)
        else: chapters=None; execution=_render_single(preflight,project,output)
        source_channels=int(audio_stream(probe_media(Path(preflight["sections"][0]["resolved_path"]))).get("channels"))
        metadata_sidecar=sidecar_path(output)
        write_json_atomic(metadata_sidecar,{"status":"AUTHORIZED_METADATA_SIDECAR","approved_output":False,"authorization_id":preflight["authorization"]["authorization_id"],"authorization_sha256":authorization_sha256,"metadata_policy":preflight["metadata_preflight"],"canonical_metadata":preflight["canonical_metadata"],"output":str(output),"output_sha256":sha256_file(output)})
        validation=validate_output(output,profile,source_channels,preflight["canonical_metadata"],chapters,preflight["authorized_timeline_ns"],metadata_sidecar)
        transition_plan=execution.get("transition_plan")
        if profile.kind=="m4b":
            configured={x["id"]:x for x in project["sections"]}; rate=int(profile.config["sample_rate_hz"]); decoded={}; peak_pass=True
            for index,section in enumerate(preflight["sections"]):
                start=round(chapters[index]["start_seconds"]*rate); end=start+round(section["duration_ns"]*rate/1e9); measured=measure_presentation(output,rate,2,start,end); decoded[section["id"]]=measured
                role=configured[section["id"]].get("kind","narration"); ceiling=float(profile.config["processing"][f"{role}_true_peak_ceiling_dbtp"]); peak_pass=peak_pass and float(measured["true_peak_dbtp"])<=ceiling
            validation["decoded_sections"]=decoded; validation["checks"]["decoded_section_true_peaks"]=peak_pass
        if profile.kind=="m4b" and transition_plan:
            narration_section=next(s for s in preflight["sections"] if configured[s["id"]].get("kind")=="narration"); music_section=next(s for s in preflight["sections"] if configured[s["id"]].get("kind")=="music"); n_out=decoded[narration_section["id"]]; m_out=decoded[music_section["id"]]; delta=float(m_out["integrated_lufs"])-float(n_out["integrated_lufs"]); low,high=transition_plan["target_range_lu"]
            transition_pass=low<=delta<=high and float(n_out["true_peak_dbtp"])<=float(profile.config["processing"]["narration_true_peak_ceiling_dbtp"]) and float(m_out["true_peak_dbtp"])<=float(profile.config["processing"]["music_true_peak_ceiling_dbtp"])
            validation["transition"]={"decoded_narration":n_out,"decoded_music":m_out,"music_above_narration_lu":delta,"target_range_lu":[low,high],"pass":transition_pass}; validation["checks"]["decoded_transition_mastering"]=transition_pass; validation["technical_pass"]=all(validation["checks"].values())
        validation["technical_pass"]=all(validation["checks"].values())
        if not validation["technical_pass"]: raise ValidationError("Decoded output failed independent validation")
        plans=execution.get("true_peak_plans",{}); one=execution.get("true_peak_plan")
        limiter=any(p.get("limiter_executed") for p in plans.values()) or bool(one and one.get("limiter_executed"))
        executed={op:True for op in sorted(profile.operations)}; executed["true_peak_method"]="static_gain_and_limiter" if limiter else "static_gain"; validated_operations=_validated_operations(profile,validation)
        if not all(validated_operations.values()): raise ValidationError("One or more executed operations lack independent validation evidence")
        write_json_atomic(metadata_sidecar,{"status":"VERIFIED_METADATA_SIDECAR","approved_output":True,"authorization_id":preflight["authorization"]["authorization_id"],"authorization_sha256":authorization_sha256,"metadata_policy":preflight["metadata_preflight"],"canonical_metadata":preflight["canonical_metadata"],"metadata_validation":validation["metadata"],"output":str(output),"output_sha256":sha256_file(output)})
        evidence={"status":"COMPLETED","created_at":utc_now(),"output":str(output),"output_sha256":sha256_file(output),"metadata_sidecar":str(metadata_sidecar),"metadata_sidecar_sha256":sha256_file(metadata_sidecar),"authorization_sha256":authorization_sha256,"operations":{"requested":sorted(profile.operations),"executed":executed,"validated":validated_operations},"processing":execution,"encoder_timing":inspect_encoder_timing(output),"validation":validation}
        manifest=output.with_suffix(output.suffix+".manifest.json"); write_json_atomic(manifest,evidence); evidence["manifest"]=str(manifest); complete_authorization(state,"COMPLETED",evidence); return evidence
    except Exception as error:
        failure=output.with_suffix(output.suffix+".failure.json"); diagnostic={"status":"FAILED","approved_output":False,"failed_at":utc_now(),"authorization_id":preflight["authorization"]["authorization_id"],"authorization_sha256":authorization_sha256,"destination":str(output),"output_exists":output.exists(),"output_sha256":sha256_file(output) if output.exists() else None,"error_type":type(error).__name__,"message":str(error)}; write_json_atomic(failure,diagnostic); diagnostic["failure_manifest"]=str(failure); diagnostic["failure_manifest_sha256"]=sha256_file(failure); complete_authorization(state,"FAILED",diagnostic); raise
