# frozen_string_literal: true

# Run inside Canvas by `canvas.sh token`. Replaces the admin API token and
# prints the new one for canvas.sh, which stores it in the state file.
admin = Pseudonym.active.by_unique_id("admin@canvas.invalid").first!.user
purpose = "purplex-local"
admin.access_tokens.active.where(purpose:).find_each(&:destroy)
puts "PURPLEX_TOKEN=#{admin.access_tokens.create!(purpose:).full_token}"
