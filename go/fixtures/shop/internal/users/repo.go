package users

import "gorm.io/gorm"

// Repo reads and writes users with GORM.
type Repo struct {
	DB *gorm.DB
}

// List returns every user.
func (r *Repo) List() ([]User, error) {
	var found []User
	err := r.DB.Where("deleted_at IS NULL").Find(&found).Error
	return found, err
}

// Create adds a user.
func (r *Repo) Create(u *User) error {
	return r.DB.Create(u).Error
}

// Rename changes a user's name.
func (r *Repo) Rename(id uint, name string) error {
	return r.DB.Model(&User{}).Where("id = ?", id).Update("name", name).Error
}

// Move gives a user a new street.
func (r *Repo) Move(id uint, street string) error {
	return r.DB.Table("user_addresses").Where("user_id = ?", id).Update("street", street).Error
}
