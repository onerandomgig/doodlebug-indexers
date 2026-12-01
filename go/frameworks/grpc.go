package frameworks

import (
	"go/types"
	"strings"
)

// GRPC finds services registered with pb.RegisterRouteGuideServer(server, impl): every method of the
// service that impl implements in the repository is a use case, method RPC, at the method's full name,
// "/routeguide.RouteGuide/GetFeature". The generated code is not read; its types are.
var GRPC = grpcServices{}

type grpcServices struct{}

func (grpcServices) Visit(c *Code, call Call) {
	f := call.Callee
	name := f.Name()
	sig := f.Type().(*types.Signature)
	if receiverName(f) != "" || !strings.HasPrefix(name, "Register") || !strings.HasSuffix(name, "Server") ||
		sig.Params().Len() != 2 || len(call.Expr.Args) != 2 || !fromGRPC(sig.Params().At(0).Type()) {
		return
	}
	service, ok := sig.Params().At(1).Type().Underlying().(*types.Interface)
	impl := call.Info.TypeOf(call.Expr.Args[1])
	if !ok || impl == nil {
		return
	}
	short := strings.TrimSuffix(strings.TrimPrefix(name, "Register"), "Server")
	for i := 0; i < service.NumMethods(); i++ {
		method := service.Method(i)
		if !method.Exported() {
			continue // mustEmbedUnimplemented...
		}
		found, _, _ := types.LookupFieldOrMethod(impl, true, nil, method.Name())
		m, ok := found.(*types.Func)
		if !ok {
			continue
		}
		fid := c.FuncOfObj(m)
		if fid < 0 {
			continue // left to the embedded Unimplemented...Server
		}
		c.Routes = append(c.Routes, Route{Method: "RPC", Path: fullName(f.Pkg(), short, method.Name()), Fn: fid,
			Pos: m.Pos(), End: m.Pos(), Edges: []Edge{{To: fid, Line: c.Line(m.Pos()), Kind: "call"}}, Handler: fid})
	}
}

// fromGRPC is true for grpc.ServiceRegistrar or *grpc.Server.
func fromGRPC(t types.Type) bool {
	if p, ok := t.(*types.Pointer); ok {
		t = p.Elem()
	}
	n, ok := t.(*types.Named)
	return ok && n.Obj().Pkg() != nil && n.Obj().Pkg().Path() == "google.golang.org/grpc"
}

// fullName is the generated RouteGuide_GetFeature_FullMethodName when there is one, else /RouteGuide/GetFeature.
func fullName(pkg *types.Package, service, method string) string {
	if c, ok := pkg.Scope().Lookup(service + "_" + method + "_FullMethodName").(*types.Const); ok {
		if value := c.Val().ExactString(); len(value) > 2 {
			return strings.Trim(value, `"`)
		}
	}
	return "/" + service + "/" + method
}
