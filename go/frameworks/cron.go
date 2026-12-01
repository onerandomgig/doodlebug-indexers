package frameworks

import "go/ast"

// Cron finds jobs put on a schedule: robfig/cron's c.AddFunc("@every 1m", job), AddJob and Schedule
// (a Job's Run method), and gocron's Do(job) and NewTask(job). The job keeps running on its own, and
// handing it to the scheduler is not a callback a request runs.
var Cron = scheduler{}

type scheduler struct{}

var schedules = map[string][]string{
	"github.com/robfig/cron":     {"AddFunc", "AddJob", "Schedule"},
	"github.com/go-co-op/gocron": {"Do", "NewTask"},
}

func (scheduler) Visit(c *Code, call Call) {
	for pkg, names := range schedules {
		if !inPackages(call.Callee, []string{pkg}) || !contains(names, call.Callee.Name()) {
			continue
		}
		for _, arg := range call.Expr.Args {
			fid := c.FuncOf(call.Info, arg)
			if fid < 0 {
				if t := call.Info.TypeOf(arg); t != nil {
					fid = c.MethodOn(t, "Run") // a cron.Job
				}
			}
			if fid >= 0 {
				c.Scheduled[fid] = true
				c.Scheduler[ast.Unparen(arg).Pos()] = true
			}
		}
	}
}
