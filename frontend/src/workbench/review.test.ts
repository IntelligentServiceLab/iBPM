import { describe, expect, it, vi } from 'vitest'
import { EMPTY_BPMN_XML } from './defaultXml'
import { createMockReviewRepository } from './review'

const submission = {
  format: 'bpmn_xml' as const,
  content: EMPTY_BPMN_XML,
  notation: 'bpmn' as const,
  create_new_version: true as const,
  title: '采购审批',
  description: '采购申请与审批流程',
  edit_summary: '增加财务复核',
}

describe('mock process review repository', () => {
  it('keeps submitted reviews in memory and publishes only after approval', async () => {
    const publish = vi.fn().mockResolvedValue({
      process_id: 'process_published',
      status: 'published',
      created_at: '2026-08-02T00:00:00Z',
    })
    const repository = createMockReviewRepository({ publish })

    const pending = await repository.submitReview(submission)
    expect(pending.status).toBe('pending_review')
    expect(await repository.listReviews()).toHaveLength(1)
    expect(publish).not.toHaveBeenCalled()

    const published = await repository.approve(pending.review_id)
    expect(published.status).toBe('published')
    expect(published.publication?.process_id).toBe('process_published')
    expect(publish).toHaveBeenCalledOnce()
  })

  it('requires a reviewer comment when requesting changes', async () => {
    const repository = createMockReviewRepository({ publish: vi.fn() })
    const pending = await repository.submitReview(submission)

    await expect(repository.requestChanges(pending.review_id, '  ')).rejects.toThrow('Enter a reason for requesting changes.')
    const returned = await repository.requestChanges(pending.review_id, '补充异常分支')
    expect(returned.status).toBe('changes_requested')
    expect(returned.reviewer_comment).toBe('补充异常分支')
  })
})
