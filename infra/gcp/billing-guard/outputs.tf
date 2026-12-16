output "function" {
  value = google_cloudfunctions2_function.guard.id
}

output "cost_limit" {
  value = var.cost_limit
}
