"""English Qwen runtime prompt examples; authored, not model or training results."""
from evaluation.generation.reviewed_examples import activity, branch, gateway


def example(key, requirement, steps):
    return {'id': key, 'requirement': requirement, 'plan': {
        'version': '1.0', 'status': 'plan', 'title': key, 'lanes': [],
        'flow': {'start': {'name': 'Start', 'lane': None},
                 'end': {'name': 'End', 'lane': None}, 'steps': steps}}}


def runtime_examples():
    a, b = 'Review photographs', 'Review legal documents'
    return [
        example('at-least-one-review',
            'Record the application. Depending on the requested review, review photographs, '
            'review legal documents, or both. At least one is required. When both are selected '
            'they are independent. Archive the application after the selected work finishes.', [
                activity('Record application'), gateway('xor', [
                    branch('Photograph review only', activity(a)),
                    branch('Legal review only', activity(b)),
                    branch('Both reviews requested', gateway('and', [
                        {'steps': [activity(a)]}, {'steps': [activity(b)]}]))]),
                activity('Archive application')]),
        example('successive-parallel-stages',
            'Register the request. Check stock and estimate cost in parallel. After both finish, '
            'prepare packaging and arrange transport in parallel. Complete both before dispatch.', [
                activity('Register request'), gateway('and', [
                    {'steps': [activity('Check stock')]}, {'steps': [activity('Estimate cost')]}]),
                gateway('and', [{'steps': [activity('Prepare packaging')]},
                                {'steps': [activity('Arrange transport')]}]), activity('Dispatch')]),
        example('or-with-stated-none-case',
            'Receive the campaign. Publish online if online promotion is needed and prepare a '
            'display if on-site promotion is needed; both may apply. If neither is needed, '
            'record that no promotion is needed. Summarize after all selected work completes.', [
                activity('Receive campaign'), gateway('or', [
                    branch('Online promotion needed', activity('Publish online')),
                    branch('On-site promotion needed', activity('Prepare display')),
                    {'kind': 'default', 'steps': [activity('Record no promotion needed')]}]),
                activity('Summarize results')]),
        example('post-test-loop',
            'Register the item once. Calibrate and inspect it, repeating both if inspection '
            'fails. When inspection passes, dispatch the item.', [
                activity('Register item'), {'type': 'loop', 'entry_lane': None,
                    'decision_lane': None, 'body': [activity('Calibrate item'), activity('Inspect item')],
                    'continue_condition': 'Inspection failed', 'exit_condition': 'Inspection passed'},
                activity('Dispatch item')]),
    ]
