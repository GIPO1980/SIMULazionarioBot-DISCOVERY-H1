"""Point-in-time CANDLE forward-outcome evaluator; no detector imports."""
from __future__ import annotations
import hashlib,json,math
from dataclasses import asdict,dataclass
from datetime import datetime,timezone
from typing import Mapping,Sequence

VERSION="1.0.0"
SOURCES={"FRATTAB_CERTIFIED","HISTORICAL_ARCHIVE_CERTIFIED","MRC_CERTIFIED_ARCHIVE"}

def _dt(v):
    d=v if isinstance(v,datetime) else datetime.fromisoformat(str(v).replace("Z","+00:00"))
    if d.tzinfo is None: raise ValueError("timezone_required")
    return d.astimezone(timezone.utc)

def _num(v,k):
    try:n=float(v)
    except (TypeError,ValueError) as e:raise ValueError("invalid_"+k) from e
    if not math.isfinite(n):raise ValueError("invalid_"+k)
    return n

@dataclass(frozen=True)
class CandleOutcomePolicy:
    horizon_bars:int
    target_pct:float
    stop_pct:float
    neutral_band_pct:float=0.0
    def validate(self):
        if not isinstance(self.horizon_bars, int) or isinstance(self.horizon_bars, bool) or self.horizon_bars < 1:
            raise ValueError("invalid_policy_horizon")
        values = (self.target_pct, self.stop_pct, self.neutral_band_pct)
        if not all(math.isfinite(float(value)) for value in values):
            raise ValueError("non_finite_policy_threshold")
        if self.target_pct <= 0 or self.stop_pct <= 0 or self.neutral_band_pct < 0:
            raise ValueError("invalid_policy_threshold")

def evaluate_candle_outcome(event:Mapping,future_bars:Sequence[Mapping],*,policy:CandleOutcomePolicy,
                            evaluated_at,source,source_manifest_sha256):
    """Bars must be complete and ordered; bar_close_time is the closing timestamp."""
    policy.validate()
    evaluated=_dt(evaluated_at);source=str(source).upper();manifest=str(source_manifest_sha256).lower()
    if source not in SOURCES or len(manifest)!=64 or any(c not in "0123456789abcdef" for c in manifest):
        raise ValueError("certified_source_and_sha256_required")
    eid=str(event.get("event_id") or "")
    if not eid:raise ValueError("event_id_required")
    side=str(event.get("direction") or "NEUTRAL").upper()
    event_close=_dt(event.get("bar_close_time"))
    if evaluated < event_close:
        raise ValueError("evaluated_at_before_event")
    entry=terminal=None;used=0;horizon_end=None
    if side not in {"LONG","SHORT"}:
        status,reason="NOT_EVALUABLE","non_directional_pattern"
    else:
        entry=_num(event.get("reference_close"),"reference_close")
        if entry<=0:raise ValueError("reference_close_must_be_positive")
        start=event_close;bars=[];previous=start
        for b in future_bars:
            stamp=_dt(b.get("bar_close_time"))
            if stamp>evaluated:raise ValueError("future_bar_after_evaluated_at")
            if stamp<=previous:raise ValueError("future_bars_not_strictly_ordered_after_event")
            previous=stamp
            if not b.get("closed",False):raise ValueError("forming_bar_not_allowed")
            o,h,l,c=(_num(b.get(k),k) for k in ("open","high","low","close"))
            if min(o,h,l,c)<=0 or h<max(o,c,l) or l>min(o,c,h):raise ValueError("invalid_future_ohlc")
            bars.append((stamp,h,l,c))
        if not bars:
            status,reason="UNAVAILABLE","no_future_closed_bars"
        else:
            segment=bars[:policy.horizon_bars]
            target=entry*(1+policy.target_pct/100) if side=="LONG" else entry*(1-policy.target_pct/100)
            stop=entry*(1-policy.stop_pct/100) if side=="LONG" else entry*(1+policy.stop_pct/100)
            status,reason="PENDING","horizon_not_mature"
            for stamp,h,l,c in segment:
                used+=1;terminal=c;horizon_end=stamp.isoformat()
                ht=h>=target if side=="LONG" else l<=target
                hs=l<=stop if side=="LONG" else h>=stop
                if ht and hs:status,reason="AMBIGUOUS_SAME_BAR","target_and_stop_same_bar";break
                if ht:status,reason="TARGET_FIRST","target_first";break
                if hs:status,reason="STOP_FIRST","stop_first";break
            if status=="PENDING" and len(segment)==policy.horizon_bars:
                ret=(terminal/entry-1)*100*(1 if side=="LONG" else -1)
                if ret>policy.neutral_band_pct:status,reason="HORIZON_POSITIVE","above_neutral_band"
                elif ret< -policy.neutral_band_pct:status,reason="HORIZON_NEGATIVE","below_neutral_band"
                else:status,reason="HORIZON_NEUTRAL","inside_neutral_band"
            if evaluated<_dt(horizon_end):raise ValueError("evaluated_at_before_last_used_bar")
    classified = normalize_outcome({"status": status})
    identity={"event_id":eid,"status":status,"outcome_class":classified["outcome_class"],
              "outcome_taxonomy_version":classified["outcome_taxonomy_version"],
              "horizon_end":horizon_end,"policy":asdict(policy),"version":VERSION,
              "source":source,"manifest":manifest}
    oid=hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {"schema_version":1,"outcome_id":oid,"event_id":eid,"status":status,
            "outcome_class":classified["outcome_class"],
            "outcome_taxonomy_version":classified["outcome_taxonomy_version"],
            "reason":reason,"direction":side,"entry_reference":entry,"terminal_close":terminal,"bars_used":used,
            "horizon_end":horizon_end,"evaluated_at":evaluated.isoformat(),"policy":asdict(policy),
            "evaluator_version":VERSION,"source":source,"source_manifest_sha256":manifest,
            "scoring_eligible":status in {"TARGET_FIRST","STOP_FIRST","HORIZON_POSITIVE","HORIZON_NEGATIVE"}}
