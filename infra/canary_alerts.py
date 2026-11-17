"""Pure alert specification. No topic creation, subscription, publish or AWS clients."""

import re


def specification(pin, topic_arn):
    pin.validate()
    if not re.fullmatch(r"arn:aws:sns:us-east-1:414135856271:[A-Za-z0-9_-]{1,256}", topic_arn):
        raise ValueError("existing_standard_same_account_topic_required")
    fn = pin.function_name + "-wd"
    metric = "Unresolved_" + pin.run_id.replace("-", "")
    common = {
        "ComparisonOperator": "GreaterThanThreshold",
        "Threshold": 0,
        "EvaluationPeriods": 1,
        "DatapointsToAlarm": 1,
        "Period": 60,
        "Statistic": "Sum",
        "TreatMissingData": "notBreaching",
        "ActionsEnabled": False,
        "AlarmActions": [topic_arn],
    }
    return {
        "delivery_verified": False,
        "MetricFilter": {
            "LogGroupName": "/aws/lambda/" + fn,
            "FilterPattern": '{ $.canary_watchdog_status = "UNRESOLVED" }',
            "MetricTransformations": [
                {"MetricNamespace": "ConnectivityCanary", "MetricName": metric, "MetricValue": "1"}
            ],
        },
        "Alarms": {
            "Unresolved": {**common, "Namespace": "ConnectivityCanary", "MetricName": metric},
            "WatchdogError": {
                **common,
                "Namespace": "AWS/Lambda",
                "MetricName": "Errors",
                "Dimensions": [{"Name": "FunctionName", "Value": fn}],
            },
            "DeliveryFailure": {
                **common,
                "Namespace": "AWS/SQS",
                "MetricName": "ApproximateNumberOfMessagesVisible",
                "Statistic": "Maximum",
                "Dimensions": [{"Name": "QueueName", "Value": pin.function_name + "-failures"}],
            },
        },
        "required_live_evidence": [
            "existing topic ownership and confirmed intended recipient verified",
            "topic resource policy allows only exact alarms/account",
            "non-sensitive test alert delivered and receipt observed at destination",
            "alarm configurations read back with actions enabled before arming",
            "Scheduler and Lambda async failures target the exact private queue",
            "independent external deadline check reads ledger; missing signals are not success",
        ],
    }
