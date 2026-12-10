import { useState } from 'react'
import type { ReviewRecord } from './types'

interface ReviewDrawerProps {
  reviews: ReviewRecord[]
  busyReviewId: string | null
  onClose: () => void
  onApprove: (reviewId: string) => void
  onRequestChanges: (reviewId: string, comment: string) => void
}

export default function ReviewDrawer({ reviews, busyReviewId, onClose, onApprove, onRequestChanges }: ReviewDrawerProps) {
  const [comments, setComments] = useState<Record<string, string>>({})
  return <div className="drawer-backdrop" onMouseDown={(event) => { if (event.currentTarget === event.target) onClose() }}><aside className="review-drawer" role="dialog" aria-modal="true" aria-labelledby="queue-title">
    <div className="drawer-heading"><div><span className="panel-kicker">Local demo · Mock</span><h2 id="queue-title">Review queue</h2></div><button className="icon-button" type="button" onClick={onClose} aria-label="Close review queue">×</button></div>
    <p className="drawer-note">This local demo resets on refresh. It does not grant production permissions.</p>
    <div className="review-list">
      {reviews.length === 0 && <div className="queue-empty"><span>✓</span><h3>No pending reviews</h3><p>Processes submitted from the workspace appear here.</p></div>}
      {reviews.map((review) => <article className="review-card" key={review.review_id}><div className="review-card-top"><span className={`review-status ${review.status}`}>{review.status === 'pending_review' ? 'Pending review' : review.status === 'changes_requested' ? 'Changes requested' : 'Published'}</span><time>{new Date(review.updated_at).toLocaleString('en-US')}</time></div><h3>{review.submission.title}</h3><p>{review.submission.description}</p><dl><div><dt>Source</dt><dd>{review.submission.source_process_id || 'New process'}</dd></div><div><dt>Summary</dt><dd>{review.submission.edit_summary || 'Not provided'}</dd></div></dl>{review.reviewer_comment && <div className="review-comment">Review comment: {review.reviewer_comment}</div>}{review.publication && <div className="publication-result">Library ID: {review.publication.process_id}</div>}{review.status === 'pending_review' && <><label className="field-label" htmlFor={`comment-${review.review_id}`}>Requested changes</label><textarea id={`comment-${review.review_id}`} value={comments[review.review_id] || ''} onChange={(event) => setComments((current) => ({ ...current, [review.review_id]: event.target.value }))} placeholder="Describe the changes needed" rows={2} /><div className="review-actions"><button className="secondary-button" type="button" disabled={busyReviewId === review.review_id} onClick={() => onRequestChanges(review.review_id, comments[review.review_id] || '')}>Request changes</button><button className="primary-button compact" type="button" disabled={busyReviewId === review.review_id} onClick={() => onApprove(review.review_id)}>Approve and publish</button></div></>}</article>)}
    </div>
  </aside></div>
}
