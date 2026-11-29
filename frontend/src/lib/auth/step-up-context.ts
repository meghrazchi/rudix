// 0.9.0 (R09-02): the step-up token lives in the request client so marketing
// pages, which share it, carry only the few bytes that attach the header.
export {
  STEP_UP_HEADER,
  currentStepUpToken,
  runWithStepUpToken,
} from "@/lib/api/request";
