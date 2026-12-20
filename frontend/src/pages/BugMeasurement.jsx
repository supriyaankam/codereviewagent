
import { useState } from 'react';
import { apiUrl } from '../services/api';
import { useAuth } from '../context/AuthContext';

export default function BugMeasurement() {
  const { currentUser } = useAuth();

  const [results, setResults] = useState(null);
  const [r2Report, setR2Report] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [r2Error, setR2Error] = useState('');

  async function runEvaluation() {
    setLoading(true);
    setError('');
    setR2Error('');

    try {
      if (!currentUser) {
        throw new Error('Please sign in to run the evaluation.');
      }

      const token = await currentUser.getIdToken();

      // Fetch the saved R2 benchmark report
      const r2Response = await fetch(
        apiUrl('/api/evaluation/r2-report'),
        {
          headers: {
            Authorization: `Bearer ${token}`,
          },
        }
      );

      const r2Data = await r2Response.json();

      if (!r2Response.ok) {
        throw new Error(
          r2Data.detail || 'Could not load R2 benchmark report.'
        );
      }

      setR2Report(r2Data);

      // Run the existing static evaluation
      const response = await fetch(apiUrl('/api/evaluation/run'), {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${token}`,
        },
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || 'Evaluation failed.');
      }

      setResults(data);
    } catch (err) {
      setError(err.message || 'Could not run evaluation.');
    } finally {
      setLoading(false);
    }
  }

  const metrics = results?.metrics;
  const r2Metrics = r2Report?.metrics;
  const aiAvailability = r2Metrics?.ai_availability;
  const lineAudit = r2Metrics?.ai_line_reference_audit;

  const percentage = (value) =>
    `${(value * 100).toFixed(1)}%`;

  const metricCards = metrics
    ? [
        ['Precision', metrics.precision, '%'],
        ['Recall', metrics.recall, '%'],
        ['F1 Score', metrics.f1_score, '%'],
        ['True Positives', metrics.tp, ''],
        ['False Positives', metrics.fp, ''],
        ['False Negatives', metrics.fn, ''],
        ['Clean Samples', metrics.tn, ''],
        ['Other Findings', metrics.other_findings, ''],
      ]
    : [];

  const comparisonRows = r2Metrics
    ? [
        ['Static Only', r2Metrics.static_only],
        ['AI + Static', r2Metrics.ai_plus_static],
        ['AI Only (Available)', r2Metrics.ai_only_available_samples],
      ]
    : [];

  return (
    <div className="container-fluid p-4">
      {/* Page Header */}
      <div className="d-flex justify-content-between align-items-center flex-wrap gap-3 mb-4">
        <div>
          <h2 className="fw-bold mb-1">Bug Measurement</h2>
          <p className="text-muted mb-0">
            Measure CodeGuard detection performance using controlled benchmark tests.
          </p>
        </div>

        <button
          className="btn btn-primary px-4"
          onClick={runEvaluation}
          disabled={loading}
        >
          {loading ? 'Loading Results...' : 'Run Evaluation'}
        </button>
      </div>

      <div className="alert alert-info">
        These metrics represent controlled benchmark results, not real-world
        accuracy or the accuracy of an individual code review.
      </div>

      {error && <div className="alert alert-danger">{error}</div>}
      {r2Error && <div className="alert alert-warning">{r2Error}</div>}

      {/* Existing Static Evaluation */}
      <h4 className="fw-bold mb-3">Static Evaluation Results</h4>

      {!results && !loading && (
        <div className="card border-0 shadow-sm p-4 text-center mb-4">
          <h5>No static evaluation results yet</h5>
          <p className="text-muted mb-0">
            Select Run Evaluation to execute the static evaluation.
          </p>
        </div>
      )}

      {metrics && (
        <>
          <div className="row g-3 mb-4">
            {metricCards.map(([label, value, suffix]) => (
              <div className="col-12 col-sm-6 col-lg-3" key={label}>
                <div className="card border-0 shadow-sm h-100">
                  <div className="card-body">
                    <p className="text-muted mb-2">{label}</p>
                    <h3 className="fw-bold mb-0">
                      {value}{suffix}
                    </h3>
                  </div>
                </div>
              </div>
            ))}
          </div>

          <div className="card border-0 shadow-sm mb-4">
            <div className="card-body">
              <h5 className="fw-bold mb-3">Evaluation Summary</h5>
              <p>Total test cases: {metrics.total_test_cases}</p>
              <p className="mb-0">
                Evaluation type: Controlled static evaluation
              </p>
            </div>
          </div>

          <div className="card border-0 shadow-sm mb-5">
            <div className="card-body">
              <h5 className="fw-bold mb-3">Detailed Static Test Report</h5>
              <pre
              className="bg-light p-3 rounded small"
              style={{
              maxHeight: "180px",
              overflowY: "auto",
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
              marginBottom: 0,
  }}
>
  {results.report}
</pre>
            </div>
          </div>
        </>
      )}

      {loading && (
        <div className="text-center py-4">
          <div className="spinner-border text-primary" role="status" />
          <p className="text-muted mt-3">Loading benchmark results...</p>
        </div>
      )}

      {/* Full R2 Benchmark Results */}
      <div className="mt-5">
        <h3 className="fw-bold mb-3">R2 AI Benchmark Results</h3>

        {!r2Report && !loading && (
          <div className="card border-0 shadow-sm p-4 text-center">
            <p className="text-muted mb-0">
              Click Run Evaluation to load the saved R2 benchmark report.
            </p>
          </div>
        )}

        {r2Metrics && (
          <>
            <div className="alert alert-info">
              <strong>Benchmark dataset:</strong>{' '}
              {r2Report.benchmark.sample_count} samples
              ({r2Report.benchmark.buggy_sample_count} buggy and{' '}
              {r2Report.benchmark.clean_sample_count} clean).
              <br />
              Submitted source execution:{' '}
              {r2Report.benchmark.submitted_source_executed
                ? 'Enabled'
                : 'Disabled'}
            </div>

            {/* Comparison Table */}
            <div className="card border-0 shadow-sm mb-4">
              <div className="card-body">
                <h5 className="fw-bold mb-3">
                  Detection and False Positive Comparison
                </h5>

                <div className="table-responsive">
                  <table className="table table-bordered table-hover align-middle">
                    <thead className="table-light">
                      <tr>
                        <th>Approach</th>
                        <th>Detection Rate</th>
                        <th>False Positive Rate</th>
                        <th>TP</th>
                        <th>FP</th>
                        <th>TN</th>
                        <th>FN</th>
                      </tr>
                    </thead>

                    <tbody>
                      {comparisonRows.map(([name, item]) => (
                        <tr key={name}>
                          <td className="fw-semibold">{name}</td>
                          <td>{percentage(item.detection_rate)}</td>
                          <td>{percentage(item.false_positive_rate)}</td>
                          <td>{item.tp}</td>
                          <td>{item.fp}</td>
                          <td>{item.tn}</td>
                          <td>{item.fn}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>

            {/* AI Availability and Line Audit */}
            <h5 className="fw-bold mb-3">AI Validation Summary</h5>

            <div className="row g-3 mb-4">
              <div className="col-12 col-md-4">
                <div className="card border-0 shadow-sm h-100">
                  <div className="card-body">
                    <p className="text-muted">AI Available</p>
                    <h3 className="fw-bold">
                      {aiAvailability.available}
                    </h3>
                    <small className="text-muted">
                      Successful AI responses
                    </small>
                  </div>
                </div>
              </div>

              <div className="col-12 col-md-4">
                <div className="card border-0 shadow-sm h-100">
                  <div className="card-body">
                    <p className="text-muted">AI Unavailable</p>
                    <h3 className="fw-bold">
                      {aiAvailability.unavailable}
                    </h3>
                    <small className="text-muted">
                      Unavailable AI responses
                    </small>
                  </div>
                </div>
              </div>

              <div className="col-12 col-md-4">
                <div className="card border-0 shadow-sm h-100">
                  <div className="card-body">
                    <p className="text-muted">Valid AI Line References</p>
                    <h3 className="fw-bold">
                      {percentage(lineAudit.valid_line_rate)}
                    </h3>
                    <small className="text-muted">
                      {lineAudit.valid_existing_nonblank_lines} of{' '}
                      {lineAudit.returned_findings} findings
                    </small>
                  </div>
                </div>
              </div>
            </div>

            {/* Target Evaluation */}
            <div className="card border-0 shadow-sm mb-4">
              <div className="card-body">
                <h5 className="fw-bold mb-3">R2 Target Evaluation</h5>

                <p>
                  Required detection rate: at least 70%
                </p>
                <p>
                  Required false-positive rate: at most 25%
                </p>

                <div className="table-responsive">
                  <table className="table table-bordered">
                    <thead className="table-light">
                      <tr>
                        <th>Approach</th>
                        <th>Detection Target</th>
                        <th>False Positive Target</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <td>Static Only</td>
                        <td>
                          {r2Metrics.static_only.detection_rate >= 0.70
                            ? 'Met'
                            : 'Not Met'}
                        </td>
                        <td>
                          {r2Metrics.static_only.false_positive_rate <= 0.25
                            ? 'Met'
                            : 'Not Met'}
                        </td>
                      </tr>
                      <tr>
                        <td>AI + Static</td>
                        <td>
                          {r2Metrics.ai_plus_static.detection_rate >= 0.70
                            ? 'Met'
                            : 'Not Met'}
                        </td>
                        <td>
                          {r2Metrics.ai_plus_static.false_positive_rate <= 0.25
                            ? 'Met'
                            : 'Not Met'}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                <div className="alert alert-warning mb-0">
                  AI + Static meets both numerical targets with{" "}
{percentage(r2Metrics.ai_plus_static.detection_rate)} detection
and a {percentage(r2Metrics.ai_plus_static.false_positive_rate)} false-positive rate.
However, 10 of 60 AI calls were unavailable, so full AI
availability was not demonstrated. The combined result therefore
remains inconclusive for full target validation.
                </div>
              </div>
            </div>

            <p className="text-muted small">
              Line-reference audit verifies that cited lines exist and are
              nonblank. Semantic grounding is handled by the AI reviewer;
              this audit does not independently establish semantic correctness.
            </p>
          </>
        )}
      </div>
    </div>
  );
}
