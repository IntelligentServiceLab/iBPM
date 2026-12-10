"""Versioned, self-authored requirement/Plan pairs; offline-reviewed, not model results."""
EXAMPLE_PACKAGE_REVISION = "requirement-pairs-v3-draft"


def activity(name, lane=None):
    return {"type": "activity", "name": name, "lane": lane}


def branch(condition, *steps):
    return {"kind": "condition", "condition": condition, "steps": list(steps)}


def gateway(kind, branches, lane=None):
    return {"type": kind, "split_lane": lane, "merge_lane": lane, "branches": branches}


def flow(steps, start_lane=None, end_lane=None):
    return {"start": {"name": "开始", "lane": start_lane},
            "end": {"name": "结束", "lane": end_lane}, "steps": steps}


def pair(key, requirement, steps, lanes=None, start_lane=None, end_lane=None):
    return {"id": key, "requirement": requirement, "plan": {
        "version": "1.0", "status": "plan", "title": key, "lanes": lanes or [],
        "flow": flow(steps, start_lane, end_lane)}}


def reviewed_examples():
    return [
        pair("review-xor-and", "接收维修申请，由技术员审核；批准后同时检查备件和安排工位，两项完成后登记安排；拒绝则告知申请人原因。两路汇合后归档。", [
            activity("接收维修申请"), activity("技术员审核"), gateway("xor", [
                branch("批准", gateway("and", [{"steps": [activity("检查备件")]},
                    {"steps": [activity("安排工位")]}]), activity("登记安排")),
                branch("拒绝", activity("告知申请人原因"))]), activity("归档")]),
        pair("surround-loop-xor", "接收待校准仪器。每轮按机械型或电子型分别校准，汇合后记录本轮结果；结果不合格则再执行本轮，合格则退出。退出后交付仪器。", [
            activity("接收待校准仪器"), {"type": "loop", "entry_lane": None, "decision_lane": None,
                "body": [gateway("xor", [branch("机械型", activity("机械校准")),
                    branch("电子型", activity("电子校准"))]), activity("记录本轮结果")],
                "continue_condition": "结果不合格", "exit_condition": "结果合格"}, activity("交付仪器")]),
        pair("surround-subprocess-and", "登记展品，进入展开的布展检查子流程：内部开始后同时检查照明和检查固定，两项完成后内部结束。主流程随后开放展位。", [
            activity("登记展品"), {"type": "subprocess", "name": "布展检查", "lane": None,
                "flow": flow([gateway("and", [{"steps": [activity("检查照明")]},
                    {"steps": [activity("检查固定")]}])])}, activity("开放展位")]),
        pair("review-lanes-xor", "单池申请方与评审方两泳道：申请方登记场地申请，评审方审核场地申请，再按结果分支；通过由评审方确认时段，不通过由申请方登记拒绝。两路在评审方汇合，由评审方归档并结束。", [
            activity("登记场地申请", "requester"), activity("审核场地申请", "reviewer"),
            gateway("xor", [branch("通过", activity("确认时段", "reviewer")),
                branch("不通过", activity("登记拒绝", "requester"))], "reviewer"),
            activity("归档", "reviewer")], lanes=[{"key": "requester", "name": "申请方"},
                {"key": "reviewer", "name": "评审方"}], start_lane="requester", end_lane="reviewer"),
        pair("inclusive-selection", "接收展会宣传任务。需要线上宣传时发布线上公告，需要线下宣传时布置宣传栏，两项条件独立，可以同时满足；均不需要时默认登记暂不宣传。等待选中的路径全部完成后汇总记录并结束。", [
            activity("接收展会宣传任务"), gateway("or", [branch("需要线上宣传", activity("发布线上公告")),
                branch("需要线下宣传", activity("布置宣传栏")),
                {"kind": "default", "steps": [activity("登记暂不宣传")]}]), activity("汇总记录")]),
    ]
