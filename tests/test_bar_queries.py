"""Pure native-capability/resource bar contract; no strategy retention policy."""
import pandas as pd
import pytest

from qmt_bridge.bar_queries import (BAR_PERIODS, BarReadLimits, validate_bar_read,
    validate_bar_result,validate_core_bar_read,plan_bar_reads,merge_bar_frames)
from qmt_bridge.pipe_control import PipeControlError

LIMITS=BarReadLimits()


def test_duplicate_bars_are_checked_even_inside_a_single_native_page():
    from qmt_bridge.bar_queries import merge_bar_frames
    same=pd.DataFrame({"close":[1.,1.]},index=["20200101","20200101"])
    assert len(merge_bar_frames([same]))==1
    different=same.copy();different.iloc[1,0]=2.
    with pytest.raises(PipeControlError,match="overlapping"):
        merge_bar_frames([different])


@pytest.mark.parametrize("period", sorted(BAR_PERIODS - {"1mon"}))
def test_general_positive_count_accepts_old_future_empty_dates_and_opaque_codes(period):
    for start,end in (("19900101",""),("",""),("20300101","20301231")):
        p=dict(stock_list=["OPAQUE.MARKET"],period=period,count=5000,start_time=start,end_time=end,
               dividend_type="back_ratio",fill_data=True,subscribe=False)
        assert validate_bar_read(p,LIMITS)==p


@pytest.mark.parametrize("change", [
    {"count":0},{"count":True},{"count":5001},{"count":-2},
    {"count":-1},{"stock_list":[]},{"stock_list":["x"]*21},
    {"period":"7m"},{"dividend_type":"unknown"},{"fill_data":0},{"subscribe":"false"},
    {"start_time":"20260230"},{"start_time":False},{"end_time":0},
    {"start_time":"20261016110000","end_time":"20261016100000"},{"download":True},
])
def test_invalid_native_envelope_rejects(change):
    p=dict(stock_list=["symbol"],period="1m",count=1,start_time="",end_time="")
    p.update(change)
    with pytest.raises(PipeControlError):validate_bar_read(p,LIMITS)


@pytest.mark.parametrize("period", ["1m","5m","15m","30m","60m","2d"])
def test_count_all_keeps_actual_short_window_classification(period):
    p=dict(stock_list=["x"]*4,period=period,count=-1,start_time="20260101",end_time="20260108")
    assert validate_core_bar_read(p,LIMITS)==p
    with pytest.raises(PipeControlError):validate_core_bar_read(dict(p,end_time="20260109"),LIMITS)
    with pytest.raises(PipeControlError):validate_core_bar_read(dict(p,stock_list=["x"]*5),LIMITS)


def test_monthly_bars_are_refused_before_reaching_the_terminal():
    p=dict(stock_list=["00700.HK"],period="1mon",count=-1,start_time="20250101",end_time="20261101")
    with pytest.raises(PipeControlError,match="1mon"):validate_bar_read(p,LIMITS)
    with pytest.raises(PipeControlError,match="1mon"):validate_bar_read(dict(p,count=5,start_time="",end_time=""),LIMITS)


@pytest.mark.parametrize("period", ["1d","1w"])
def test_count_all_daily_like_window_is_not_intraday_window(period):
    p=dict(stock_list=["x"],period=period,count=-1,start_time="20160101",end_time="20260101")
    assert validate_core_bar_read(p,LIMITS)==p
    with pytest.raises(PipeControlError):validate_core_bar_read(dict(p,start_time="20100101"),LIMITS)


def test_response_budget_for_count_all_is_independent_of_positive_count_cap():
    frame=pd.DataFrame({"close":[1.]*5001},index=pd.date_range("20260101",periods=5001,freq="min"))
    validate_bar_result({"x":frame},{"count":-1},BarReadLimits(max_response_rows=6000))
    with pytest.raises(PipeControlError):validate_bar_result({"x":frame},{"count":-1},BarReadLimits(max_response_rows=5000))
    with pytest.raises(PipeControlError):validate_bar_result({"x":frame},{"count":5000},LIMITS)


def test_native_label_validity_is_checked_without_date_retention_or_range_invention():
    validate_bar_result({"x":pd.DataFrame({"close":[1.]},index=["19900101"])},{"count":1},LIMITS)
    with pytest.raises(PipeControlError):validate_bar_result({"x":pd.DataFrame({"close":[1.]},index=["20260230"])},{"count":1},LIMITS)
    with pytest.raises(PipeControlError):validate_bar_result({"x":[1,2]},{"count":2},LIMITS)


@pytest.mark.parametrize("field,value", [("max_count",True),("max_symbols",0),("max_all_intraday_days",-1)])
def test_resource_budget_type_errors_are_explicit(field,value):
    with pytest.raises(ValueError):BarReadLimits(**{field:value})


def test_fifteen_year_logical_daily_query_is_paged_without_public_age_limit():
    p=dict(stock_list=["old.stock"],period="1d",count=-1,start_time="20100104",end_time="20251016",
           dividend_type="back_ratio",fill_data=True,subscribe=False)
    before=dict(p)
    assert validate_bar_read(p,LIMITS)==p
    pages=plan_bar_reads(p,LIMITS)
    assert len(pages)==2 and p==before
    assert pages[0]["start_time"]==p["start_time"] and pages[-1]["end_time"]==p["end_time"]
    assert pages[0]["end_time"][:8]==pages[1]["start_time"][:8]
    for page in pages:
        assert validate_core_bar_read(page,LIMITS)==page
        for field in ("stock_list","period","count","dividend_type","fill_data","subscribe"):
            assert page[field]==p[field]


def test_logical_symbols_and_dates_both_page_with_bounded_request_count():
    p=dict(stock_list=["code"+str(i) for i in range(10)],period="1d",count=-1,
        start_time="20100101",end_time="20251016",fill_data=False)
    pages=plan_bar_reads(p,LIMITS)
    assert len(pages)==6 and all(len(page["stock_list"])<=4 for page in pages)
    assert set().union(*(set(page["stock_list"]) for page in pages))==set(p["stock_list"])
    with pytest.raises(PipeControlError,match="max_requests"):
        plan_bar_reads(p,BarReadLimits(max_requests=5))


def test_positive_count_is_single_request_even_for_long_explicit_history():
    p=dict(stock_list=["code"],period="1d",count=5000,start_time="19900101",end_time="20261016",fill_data=True)
    assert plan_bar_reads(p,LIMITS)==[p]


def test_paged_two_day_bars_keep_native_short_window_and_detectable_overlap():
    p=dict(stock_list=["x"],period="2d",count=-1,start_time="20260101",end_time="20260120")
    pages=plan_bar_reads(p,LIMITS)
    assert len(pages)==3
    for page in pages:validate_core_bar_read(page,LIMITS)
    assert all(a["end_time"][:8]==b["start_time"][:8] for a,b in zip(pages,pages[1:]))


def test_merge_identical_native_overlap_deduplicates_without_unit_conversion():
    first=pd.DataFrame({"close":[1.,2.],"volume":[123,456],"amount":[100.5,200.5]},index=["20100104","20200101"])
    second=pd.DataFrame({"close":[2.,3.],"volume":[456,789],"amount":[200.5,300.5]},index=["20200101","20251016"])
    result=merge_bar_frames([first,second])
    assert list(result.index)==["20100104","20200101","20251016"]
    assert result["volume"].tolist()==[123,456,789] and result["amount"].tolist()==[100.5,200.5,300.5]


@pytest.mark.parametrize("field", ["close","volume","amount"])
def test_merge_conflicting_overlap_fails_instead_of_choosing_a_version(field):
    first=pd.DataFrame({"close":[2.],"volume":[456],"amount":[200.5]},index=["20200101"])
    second=first.copy();second.loc["20200101",field]+=1
    with pytest.raises(PipeControlError,match="overlapping"):
        merge_bar_frames([first,second])


def test_page_boundary_keeps_the_earlier_pre_close():
    # 03968.HK 20160902: the later page's first bar reports preClose == close.
    first=pd.DataFrame({"close":[19.4,19.68],"preClose":[19.2,19.4]},index=["20160901","20160902"])
    second=pd.DataFrame({"close":[19.68,19.9],"preClose":[19.68,19.68]},index=["20160902","20160905"])
    merged=merge_bar_frames([first,second])
    assert list(merged.index)==["20160901","20160902","20160905"]
    assert merged.loc["20160902","preClose"]==19.4
    second.iloc[0,0]=19.7
    with pytest.raises(PipeControlError,match="overlapping"):
        merge_bar_frames([first,second])
