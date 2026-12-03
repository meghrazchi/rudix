# Not-found threshold calibration (R12-10)

Status: not calibrated. `calibrate_not_found_threshold` (backend
`app/domains/chat/services/not_found_calibration.py`) takes the pre-generation confidence score
and the answerable flag of each evaluation question and returns the threshold with the best
refusal accuracy, plus the accuracy at the current threshold. Run it on the measured evaluation
set (R12-11) and record the sets, the chosen value, and both accuracies here before setting a
profile's `not_found_threshold`. No value is recorded yet.
