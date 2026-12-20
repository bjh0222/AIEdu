"""Historical display projections remain valid; structural edits remain detectable."""
from copy import deepcopy

import pytest

from test_v2_inherited_format_runtime import candidates


def fixture_unit():
    from app.v2.format_runtime import EXERCISE_LAYOUT
    from app.v2.items import normalize_items
    value = candidates()
    for item in value['items']:
        item['answer']['final'] = '答案：' + item['answer']['final']
        if item['question_type'] == '综合题':
            item['answer']['display_reasoning'] = '解析：' + item['answer']['display_reasoning']
    items = normalize_items(value, 'exercise', 'u', EXERCISE_LAYOUT, ['习题2.1'])
    return {'unit_id': 'u', 'title': '合成章节', 'artifact_role': 'exercise',
            'artifact_roles': ['exercise', 'answer'], 'format_contract': EXERCISE_LAYOUT, 'items': items}


@pytest.mark.parametrize('version', [1, 2, 3, 4])
def test_exact_historical_layout_keeps_original_bytes_and_rejects_edits(version):
    from app.v2.format_runtime import check_layout
    from app.v2.items import render_unit_items
    unit = fixture_unit()
    unit['body'] = render_unit_items(unit['items'], unit, projection_version=version)
    original = deepcopy(unit)
    assert check_layout(unit) and unit == original
    assert ('答案：答案：' in unit['body']) == (version < 3)
    assert ('解析：解析：' in unit['body']) == (version < 3)
    assert ('- [ ]\n' in unit['body']) == (version == 1)
    assert ('\n' * 6 + '### 参考答案' in unit['body']) == (version >= 4)
    for old, new in [('**1.**', '**99.**'), ('### 参考答案', '### 答案被删改'),
                     ('合成判断题。', 'different question'), ('正确', 'incorrect answer')]:
        changed = {**unit, 'body': unit['body'].replace(old, new, 1)}
        assert changed['body'] != unit['body'] and not check_layout(changed)
    assert not check_layout({**unit, 'body': unit['body'] + '\nextra paragraph'})
    assert check_layout({**unit, 'layout_projection_version': version})
    assert not check_layout({**unit, 'layout_projection_version': 999})
    assert not check_layout({**unit, 'layout_projection_version': True})
    if version < 3:
        assert not check_layout({**unit, 'layout_projection_version': 3})


def test_answer_gap_normalizer_keeps_five_blank_lines_and_ignores_fences():
    from app.v2.format_runtime import normalize_answer_heading_gap
    raw = '```md\n### 参考答案\n```\n\n题末\n\n### 参考答案\n\n答案'
    body = normalize_answer_heading_gap(raw)
    assert '```md\n### 参考答案\n```' in body
    assert body.count('\n' * 6 + '### 参考答案') == 1


def test_new_projection_and_export_keep_clean_labels_and_coupled_roles():
    from app.v2.items import project_units, render_unit_items
    unit = fixture_unit()
    body = render_unit_items(unit['items'], unit)
    from app.v2.format_runtime import JUDGEMENT_CHECKBOX
    assert JUDGEMENT_CHECKBOX in body and '- [ ] 待判断' not in body
    assert '答案：答案：' not in body and '解析：解析：' not in body
    assert '\n' * 6 + '### 参考答案' in body
    projected = list(project_units([unit]))
    assert {u['artifact_role'] for u in projected} == {'exercise', 'answer'}
    assert all('### 参考答案' in u['body'] for u in projected)


def test_judgement_checkbox_is_right_aligned_in_both_layouts():
    """规范 v27：判断题作答位一律是 wrapper 投影的右对齐复选框，两种版式都不得退化为左对齐 GFM。"""
    from app.v2.format_runtime import JUDGEMENT_CHECKBOX
    from app.v2.items import render_unit_items

    unit = fixture_unit()
    exercise_body = render_unit_items(unit["items"], unit)
    judgements = [i for i in unit["items"] if i["question_type"] == "判断题"]
    assert judgements and exercise_body.count(JUDGEMENT_CHECKBOX) == len(judgements)
    assert "- [ ]" not in exercise_body and "<input" not in exercise_body.replace(JUDGEMENT_CHECKBOX, "")

    from app.v2.adaptive_format import render as adaptive_render
    adaptive_unit = {"title": "合成方法甲", "section_number": 1,
                     "output_design": {"answer_placement": "unit_end", "explanation_policy": "full"}}
    adaptive_items = [{"ordinal": 1, "question_form": "judgement", "stem_markdown": "合成判断题。",
                       "answer": {"final": "对", "reasoning": "判定依据", "display_reasoning": "对"}}]
    adaptive_body = adaptive_render(adaptive_items, adaptive_unit)
    assert JUDGEMENT_CHECKBOX in adaptive_body
    assert adaptive_body.index("合成判断题。") < adaptive_body.index(JUDGEMENT_CHECKBOX)


def test_adaptive_renderer_projects_frozen_blueprint_sections():
    from app.v2.adaptive_format import render

    items = [
        {"ordinal": index, "question_form": "constructed_response",
         "stem_markdown": f"题{index}", "answer": {"final": f"答{index}", "reasoning": "步骤"}}
        for index in range(1, 5)
    ]
    unit = {
        "title": "合成专题",
        "section_number": 1,
        "required_sections": [
            "### 一、易错辨析",
            "#### 条件辨析/纠错题",
            "### 二、训练",
            "#### 构造性证明题",
            "#### 综合应用题",
            "### 参考答案",
        ],
        "teaching_arrangement": {
            "question_blueprint": [
                {"group": "易错辨析：条件辨析与纠错", "quantity": 1},
                {"group": "训练：构造性证明", "quantity": 2},
                {"group": "训练：综合应用", "quantity": 1},
            ]
        },
        "output_design": {"answer_placement": "unit_end", "explanation_policy": "concise"},
    }
    body = render(items, unit)
    assert body.startswith("## 一、合成专题")
    assert body.count("### 一、易错辨析") == 1
    assert body.count("### 二、训练") == 1
    assert body.count("#### 条件辨析/纠错题") == 1
    assert body.count("#### 构造性证明题") == 1
    assert body.count("#### 综合应用题") == 1
    assert body.index("#### 条件辨析/纠错题") < body.index("#### 构造性证明题") < body.index("#### 综合应用题")
    assert body.index("### 参考答案") > body.index("#### 综合应用题")


def test_adaptive_renderer_groups_with_h3_only_contract():
    from app.v2.adaptive_format import render

    items = [
        {"ordinal": index, "question_form": "constructed_response",
         "stem_markdown": f"题{index}", "answer": {"final": f"答{index}", "reasoning": "步骤"}}
        for index in range(1, 4)
    ]
    unit = {
        "title": "合成专题",
        "section_number": 1,
        "required_sections": ["### 一、易错辨析", "### 二、训练", "### 参考答案"],
        "teaching_arrangement": {
            "question_blueprint": [
                {"group": "易错辨析：辨析", "quantity": 1},
                {"group": "训练：证明", "quantity": 2},
            ]
        },
        "output_design": {"answer_placement": "unit_end", "explanation_policy": "concise"},
    }
    body = render(items, unit)
    assert body.count("### 一、易错辨析") == 1
    assert body.count("### 二、训练") == 1
    assert body.index("### 一、易错辨析") < body.index("**1.**")
    assert body.index("### 二、训练") < body.index("**2.**")
    assert body.index("### 参考答案") > body.index("**3.**")


def test_review_adapter_is_bound_to_exact_source_and_preserves_original_spec():
    from app.v2.contracts import sha
    from app.v2.format_runtime import presentation_contract
    from app.v2.items import render_unit_items
    unit = fixture_unit()
    unit['body'] = render_unit_items(unit['items'], unit, projection_version=1)
    unit['content_hash'] = sha(unit['body'])
    bindings = [{'artifact_role': 'exercise', 'snapshot_hash': sha('original'),
                 'snapshot': {'checkbox': '<input type="checkbox">'}}]
    original = deepcopy((unit, bindings))
    policy = presentation_contract(unit, bindings)
    assert policy['matching_projection_versions'] == [1]
    assert policy['source_hash'] == unit['content_hash']
    assert policy['source_spec_snapshot_hashes'] == [bindings[0]['snapshot_hash']]
    assert policy['learner_projection_hash'] != unit['content_hash']
    assert 'right-aligned' in policy['rules']['checkbox'] and 'premises' in policy['rules']['semantic_scope']
    assert policy['professional_certification'] is False and (unit, bindings) == original
    assert presentation_contract({**unit, 'content_hash': 'wrong'}, bindings) is None
    changed = unit['body'] + 'extra content'
    assert presentation_contract({**unit, 'body': changed, 'content_hash': sha(changed)}, bindings) is None
    assert presentation_contract({**unit, 'format_contract': 'other'}, bindings) is None


def test_effective_presentation_reaches_both_checks_but_not_blind_or_item_requests(client, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4
    from test_v2_optimization import heading_task
    from app.db import SessionLocal
    from app.v2 import checker_batch
    from app.v2.contracts import sha
    from app.v2.items import render_unit_items
    from app.v2.quality import check_snapshot
    from app.v2.runtime import job, load
    _, snapshot = heading_task(client)
    with SessionLocal() as db:
        state = load(job(db, snapshot['run_id']).state_json)
    unit = fixture_unit()
    unit['body'] = render_unit_items(unit['items'], unit, projection_version=1)
    unit['content_hash'] = sha(unit['body'])
    state['context']['domain_key'] = 'math_logic'
    state['plan']['units'] = [
        {'unit_id': 'u', 'title': '合成章节', 'artifact_role': 'exercise', 'source_sections': ['local section']},
        {'unit_id': 'other', 'title': 'Other chapter', 'artifact_role': 'exercise', 'source_sections': ['other section']},
    ]
    original_task = deepcopy(state['context'])
    requests = []

    def invoke(*args, **kwargs):
        requests.append(kwargs)
        data = kwargs['data']
        if kwargs['stage'] in {'checking', 'checking_perturbation'}:
            assert data['presentation_contract']['source_hash'] == unit['content_hash']
            assert 'Wrapper-owned presentation_contract' in kwargs['system']
            assert data['unit']['body'] == unit['body']
            assert kwargs['output_tokens'] == 32768
            assert data['review_scope']['scope'] == 'single_planned_unit'
            assert data['review_scope']['required_task_unit_count'] == 2
            assert data['review_scope']['local_source_sections'] == ['local section']
            assert len(data['review_scope']['planned_units']) == 2
            assert 'do not require every task chapter' in kwargs['system']
            value = {'checks': [{'item_id': c['item_id'], 'result': 'undecidable', 'findings': []} for c in data['checks']]}
        else:
            assert 'presentation_contract' not in data
            assert 'review_scope' not in data
            value = {'solutions': []} if kwargs['stage'] == 'blind_solving' else {'item_reviews': []}
        return value, {'call_id': str(uuid4()), 'model_family': 'deepseek'}

    profile = SimpleNamespace(llm_model_family='deepseek', llm_model='fixture', llm_base_url='https://fixture.invalid')
    monkeypatch.setattr(checker_batch, 'invoke', invoke)
    monkeypatch.setattr(checker_batch, 'for_role', lambda *a, **k: profile)
    monkeypatch.setattr('app.v2.capacity.get_capacity', lambda *a: {'max_output_tokens': 128000})
    checker_batch.evaluate_batch(snapshot['run_id'], 'fixture', 0, state, [unit], 'version', None,
        check_snapshot(state, [unit], 'version'), profile, profile, False)
    assert {r['stage'] for r in requests} == {'blind_solving', 'item_reviewing', 'checking', 'checking_perturbation'}
    assert state['context'] == original_task


def test_adaptive_paper_projection_adds_cover_score_table_and_type_headings():
    from app.v2.adaptive_format import LAYOUT, render

    items = [
        {"ordinal": 1, "score": 1, "question_form": "judgement", "stem_markdown": "判断一",
         "answer": {"final": "正确", "reasoning": "依据一", "display_reasoning": ""}},
        {"ordinal": 2, "score": 1, "question_form": "judgement", "stem_markdown": "判断二",
         "answer": {"final": "错误", "reasoning": "依据二", "display_reasoning": ""}},
        {"ordinal": 3, "score": 2, "question_form": "choice", "stem_markdown": "选择一",
         "answer": {"final": "A", "reasoning": "依据三", "display_reasoning": ""}},
        {"ordinal": 4, "score": 6, "question_form": "constructed_response", "stem_markdown": "综合一",
         "answer": {"final": "结论", "reasoning": "推导", "display_reasoning": "关键步骤"}},
    ]
    unit = {
        "title": "普通化学模拟卷",
        "section_number": 1,
        "artifact_role": "paper",
        "format_contract": LAYOUT,
        # Reproduce the observed failure: A supplied no required_sections.
        "required_sections": [],
        "teaching_arrangement": {"question_blueprint": [
            {"group": "判断题：基本概念", "quantity": 2},
            {"group": "选择题：单项选择", "quantity": 1},
            {"group": "综合题：综合应用", "quantity": 1},
        ]},
        "output_design": {"answer_placement": "unit_end", "explanation_policy": "concise"},
    }

    body = render(items, unit)
    assert "> 本卷满分 10 分，考试时间 120 分钟，共 4 题。" in body
    assert "| 题型 | 题号 | 题量 | 每题分值 | 小计 |" in body
    assert "| 判断题 | 1–2 | 2 | 1 | 2 |" in body
    assert "| 选择题 | 3 | 1 | 2 | 2 |" in body
    assert "| 综合题 | 4 | 1 | 6 | 6 |" in body
    assert "| 合计 | 1–4 | 4 | — | 10 |" in body
    assert body.count("### 判断题") == 1
    assert body.count("### 选择题") == 1
    assert body.count("### 综合题") == 1
    assert body.index("> 本卷满分") < body.index("| 题型 |") < body.index("### 判断题")
    assert "**1.**（1 分）判断一" in body
    assert "**3.**（2 分）选择一" in body
    assert "**4.**（6 分）综合一" in body
    assert "### 参考答案" in body

    from app.v2.contracts import sha
    from app.v2.format_runtime import check_layout
    checked = unit | {"body": body, "content_hash": sha(body)}
    assert check_layout(checked)

    from app.services import exam_check
    paper_title, paper_body = exam_check.split_papers(body)[0]
    paper = exam_check.parse_paper(paper_body)
    assert paper_title == "一、普通化学模拟卷"
    assert (paper.lead_total, paper.lead_count, paper.table_total["sub"]) == (10, 4, "10")
    assert not [v for v in exam_check.check_paper(paper) if v.code in {"E001", "E004", "E008"}]

    answers = render(items, unit, True)
    assert "本卷满分" not in answers
    assert "| 题型 |" not in answers


def test_adaptive_paper_projection_falls_back_to_contiguous_item_forms():
    from app.v2.adaptive_format import render

    items = [
        {"ordinal": 1, "score": 1, "question_form": "judgement", "stem_markdown": "判断一",
         "answer": {"final": "正确", "reasoning": "依据一", "display_reasoning": ""}},
        {"ordinal": 2, "score": 3, "question_form": "constructed_response", "stem_markdown": "综合一",
         "answer": {"final": "结论", "reasoning": "推导", "display_reasoning": "关键步骤"}},
    ]
    unit = {"title": "无蓝图试卷", "section_number": 1, "artifact_role": "paper",
            "output_design": {"answer_placement": "unit_end", "explanation_policy": "concise"}}
    body = render(items, unit)
    assert "> 本卷满分 4 分，考试时间 120 分钟，共 2 题。" in body
    assert "### 判断题" in body and "### 解答题" in body
    assert "| 判断题 | 1 | 1 | 1 | 1 |" in body
    assert "| 解答题 | 2 | 1 | 3 | 3 |" in body

def test_adaptive_paper_does_not_duplicate_objective_answer_when_reasoning_equals_final():
    from app.v2.adaptive_format import render

    items = [
        {"ordinal": 1, "score": 1, "question_form": "judgement", "stem_markdown": "判断一",
         "answer": {"final": "√", "reasoning": "√", "display_reasoning": ""}},
        {"ordinal": 2, "score": 2, "question_form": "choice", "stem_markdown": "选择一",
         "answer": {"final": "A", "reasoning": "A", "display_reasoning": ""}},
    ]
    unit = {"title": "答案去重试卷", "section_number": 1, "artifact_role": "paper",
            "output_design": {"answer_placement": "unit_end", "explanation_policy": "concise"}}
    body = render(items, unit)
    answer_body = body.split("### 参考答案", 1)[1]
    assert answer_body.count("**1.** √") == 1
    assert answer_body.count("**2.** A") == 1
    assert answer_body.count("\n√\n") == 0
    assert answer_body.count("\nA\n") == 0
