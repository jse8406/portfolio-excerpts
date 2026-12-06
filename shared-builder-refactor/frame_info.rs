//! Shared builders for the `FrameInfo` attached to an outgoing `PipelineOutput`.
//!
//! Every ruleset used to hand-roll `FrameInfo { frame_id, source_id, .. }`
//! inline at each emit site. Because there was no single constructor, per-frame
//! identity/timing fields drifted: `capture_time` was forwarded by some
//! rulesets (crowd_counting, line_crossing) and silently dropped by others
//! (ppe_violation, zone_intrusion) via `..Default::default()`. Route every
//! `FrameInfo` through one of these helpers so the fields are always populated
//! the same way and a new ruleset can't re-introduce the drift.
//!
//! Two builders because the source data comes in two shapes:
//!   * [`frame_info_from_batch`] — the per-frame CV/overlay path, where the
//!     `ResultBatch` from the inference-engine `DataStream` is in scope.
//!   * [`frame_info_from_keyframe`] — the frame-publishing path, where a
//!     [`StoredKeyframe`] fetched via `PipelineContext::fetch_frame` is in scope
//!     (carries real `width`/`height` and the frame's own timestamp).

use chrono::{DateTime, Utc};
use proto::common::frame::FrameInfo;
use proto::inference::ResultBatch;

use crate::frame::StoredKeyframe;

/// Convert a chrono UTC instant into the protobuf wall-clock timestamp used on
/// `FrameInfo.capture_time`.
fn to_proto_timestamp(ts: DateTime<Utc>) -> prost_types::Timestamp {
    prost_types::Timestamp {
        seconds: ts.timestamp(),
        nanos: ts.timestamp_subsec_nanos() as i32,
    }
}

/// Build the `FrameInfo` for a `PipelineOutput` from the inference-engine `ResultBatch` that
/// produced it, propagating every per-frame field the wire type carries.
///
/// NOTE: `frame_number` / `width` / `height` stay `None` because the engine→rule-engine
/// `ResultBatch` message does not carry them — only `frame_id` + `capture_time`
/// survive that boundary. If the egress proto gains those fields, populate them
/// here once and every ruleset picks it up for free.
pub fn frame_info_from_batch(batch: &ResultBatch) -> FrameInfo {
    FrameInfo {
        frame_id: batch.frame_id.clone(),
        source_id: batch.source_id.clone(),
        width: None,
        height: None,
        frame_number: None,
        format: None,
        metadata: None,
        capture_time: batch.capture_time,
    }
}

/// Build the `FrameInfo` for a `PipelineOutput` from a fetched keyframe, e.g.
/// the frame bundled with an event. Unlike the batch path this carries real
/// `width`/`height` and the frame's own capture timestamp. `source_id` is taken
/// from the caller (the pipeline's source) rather than the keyframe so the
/// value matches the rest of the `PipelineOutput`.
pub fn frame_info_from_keyframe(frame: &StoredKeyframe, source_id: &str) -> FrameInfo {
    FrameInfo {
        frame_id: frame.frame_id.clone(),
        source_id: source_id.to_string(),
        width: Some(frame.width),
        height: Some(frame.height),
        frame_number: None,
        format: None,
        metadata: None,
        capture_time: Some(to_proto_timestamp(frame.timestamp)),
    }
}
