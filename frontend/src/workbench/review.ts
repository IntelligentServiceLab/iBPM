import type { ReviewRecord, ReviewSubmission, UploadResponse } from './types'
import { randomUuid } from '../browserCrypto'

export interface ProcessReviewRepository {
  submitReview(submission: ReviewSubmission): Promise<ReviewRecord>
  listReviews(): Promise<ReviewRecord[]>
  approve(reviewId: string): Promise<ReviewRecord>
  requestChanges(reviewId: string, comment: string): Promise<ReviewRecord>
}

export interface PublicationAdapter {
  publish(submission: ReviewSubmission): Promise<UploadResponse>
}

export function createMockReviewRepository(publication: PublicationAdapter): ProcessReviewRepository {
  let records: ReviewRecord[] = []

  const findRecord = (reviewId: string) => {
    const record = records.find((item) => item.review_id === reviewId)
    if (!record) throw new Error('Review not found.')
    return record
  }

  const replaceRecord = (next: ReviewRecord) => {
    records = records.map((item) => item.review_id === next.review_id ? next : item)
    return next
  }

  return {
    async submitReview(submission) {
      const now = new Date().toISOString()
      const record: ReviewRecord = {
        review_id: `review_${randomUuid()}`,
        status: 'pending_review',
        submission: { ...submission, submitted_at: now },
        created_at: now,
        updated_at: now,
      }
      records = [record, ...records]
      return record
    },
    async listReviews() {
      return [...records]
    },
    async approve(reviewId) {
      const record = findRecord(reviewId)
      if (record.status !== 'pending_review') throw new Error('Only pending reviews can be approved.')
      const publicationResult = await publication.publish(record.submission)
      return replaceRecord({
        ...record,
        status: 'published',
        publication: publicationResult,
        updated_at: new Date().toISOString(),
      })
    },
    async requestChanges(reviewId, comment) {
      const record = findRecord(reviewId)
      if (record.status !== 'pending_review') throw new Error('Only pending reviews can be returned.')
      if (!comment.trim()) throw new Error('Enter a reason for requesting changes.')
      return replaceRecord({
        ...record,
        status: 'changes_requested',
        reviewer_comment: comment.trim(),
        updated_at: new Date().toISOString(),
      })
    },
  }
}
