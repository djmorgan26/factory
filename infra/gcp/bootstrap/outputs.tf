output "project_id" {
  value = google_project.factory.project_id
}

output "state_bucket" {
  value = google_storage_bucket.state.name
}

output "budget_topic" {
  value = google_pubsub_topic.budget.id
}
