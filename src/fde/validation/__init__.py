from src.fde.validation.anonymizer import AnonymizationMap, anonymize_dataframe, input_hash
from src.fde.validation.golden_sample import GoldenSampleCell, GoldenSamplePlan, build_golden_sample
from src.fde.validation.real_scorecard import RealScorecard
from src.fde.validation.triage import FailureCategory, TriageEntry, triage_failures, summary_by_category
from src.fde.validation.report import render_real_report
